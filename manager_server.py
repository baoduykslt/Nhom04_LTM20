# manager_server.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Khung Server asyncio (TCP 9004) + UDP Discovery (UDP 8004) cho đề tài LTM20.
#
# Lệnh chạy:
#   python manager_server.py --host 0.0.0.0 --port 9004
#   python manager_server.py --port 9004 --nogui

import argparse
import asyncio
import json
import logging
import os
import queue
import threading
import time
from datetime import datetime

from chat_logic import ChatRoomState, validate_name
from protocol import (
    MAX_LINE,
    MAX_NAME,
    encode_cmd,
    encode_line,
    parse_cmd,
    parse_json_arg,
    split_lines,
    validate_text,
)

DEFAULT_TCP_PORT = 9004
DEFAULT_UDP_PORT = 8004
HEARTBEAT_TIMEOUT = 15.0  # Quá 15s không có STATUS -> mất liên lạc (màu xám)
DEFAULT_SENDER = "Giảng viên"
TARGET_ALL = "all"


def build_notice_payload(noi_dung, tu: str = DEFAULT_SENDER, loai: str = "notice"):
    """(Vi) Kiểm tra và dựng payload NOTICE. Trả về (payload, lỗi)."""
    if not isinstance(noi_dung, str):
        return None, "Nội dung phải là chuỗi"
    noi_dung = noi_dung.strip()
    err = validate_text(noi_dung)
    if err:
        return None, err
    tu = (tu or DEFAULT_SENDER).strip()[:MAX_NAME] or DEFAULT_SENDER
    if loai not in ("notice", "chat"):
        loai = "notice"
    return {"noi_dung": noi_dung, "tu": tu, "loai": loai}, None


def parse_reply(arg: str):
    """(Vi) Phân tích REPLY|{noi_dung}. Trả về (nội dung, lỗi)."""
    try:
        data = parse_json_arg(arg)
    except Exception:
        return None, "REPLY sai định dạng JSON"
    text = data.get("noi_dung")
    if not isinstance(text, str):
        return None, "REPLY thiếu trường noi_dung"
    text = text.strip()
    err = validate_text(text)
    if err:
        return None, err
    return text, None


class UdpDiscoveryProtocol(asyncio.DatagramProtocol):
    """Phản hồi DISCOVER|<nhóm> bằng HERE|<tên_phòng>|<cổng_TCP>."""

    def __init__(self, room_name: str, tcp_port: int):
        self.room_name = room_name
        self.tcp_port = tcp_port
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data: bytes, addr):
        text = data.decode("utf-8", errors="replace").strip()
        cmd, _, arg = text.partition("|")
        if cmd.upper() == "DISCOVER":
            reply = f"HERE|{self.room_name}|{self.tcp_port}"
            logging.info("UDP DISCOVER từ %s:%d -> trả %s", addr[0], addr[1], reply)
            self.transport.sendto(reply.encode("utf-8"), addr)


class ManagerCore:
    """Trạng thái trung tâm của máy quản lý (chạy trong vòng sự kiện asyncio)."""

    def __init__(self, ui_queue: queue.Queue, max_clients: int = 300):
        self.ui_queue = ui_queue
        self.max_clients = max_clients
        self.chat_state = ChatRoomState()

        # Quản lý các tác tử: may -> dict thông tin + writer + last_seen
        self.agents: dict[str, dict] = {}
        self.writers: dict[asyncio.StreamWriter, str] = {}
        self.chat_writers: dict[tuple, asyncio.StreamWriter] = {}

        # TODO (Hưng - RUN/RESULT): Dùng dict này để lưu Future chờ kết quả theo ma_yc
        self.pending_runs: dict[str, asyncio.Future] = {}

    def push_ui(self, event_type: str, payload: dict):
        """Đẩy sự kiện an toàn sang hàng đợi cho giao diện tkinter."""
        self.ui_queue.put((event_type, payload))

    async def send_safe(self, writer: asyncio.StreamWriter, raw: bytes):
        """Gửi dữ liệu an toàn qua StreamWriter."""
        if writer.is_closing():
            return
        writer.write(raw)
        await writer.drain()

    def online_agents(self) -> list[str]:
        """(Vi) Danh sách tên máy đang online và còn kết nối."""
        out = []
        for name, entry in self.agents.items():
            w = entry.get("writer")
            if entry.get("status") == "online" and w is not None and not w.is_closing():
                out.append(name)
        return sorted(out)

    async def send_notice(self, targets, noi_dung: str, tu: str = DEFAULT_SENDER, loai: str = "notice") -> dict:
        """
        (Vi) Gửi NOTICE|{noi_dung, tu, loai} tới một máy ("M01"), nhóm máy (["M01","M02"])
        hoặc toàn bộ máy đang online ("all"/None). Máy offline bị bỏ qua và được báo lại.
        """
        payload, err = build_notice_payload(noi_dung, tu, loai)
        if err:
            return {"ok": False, "error": err, "sent": [], "skipped": [], "failed": []}

        if targets is None or targets == TARGET_ALL:
            targets = [TARGET_ALL]
        elif isinstance(targets, str):
            targets = [targets]
        online = self.online_agents()
        if TARGET_ALL in targets:
            names, skipped = online, []
        else:
            names = [t for t in dict.fromkeys(targets) if t in online]
            skipped = [t for t in dict.fromkeys(targets) if t not in online]

        raw = encode_cmd("NOTICE", payload)
        results = await asyncio.gather(
            *(self.send_safe(self.agents[n]["writer"], raw) for n in names),
            return_exceptions=True,
        )
        sent, failed = [], []
        for n, r in zip(names, results):
            (failed if isinstance(r, Exception) else sent).append(n)

        info = {
            "ok": bool(sent),
            "error": None if sent else "Không có máy đang chạy nào để nhận",
            "sent": sent, "skipped": skipped, "failed": failed,
            "noi_dung": payload["noi_dung"], "tu": payload["tu"], "loai": payload["loai"],
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        self.push_ui("NOTICE_SENT", info)
        logging.info("NOTICE(%s): gửi %d máy, bỏ qua %d, lỗi %d", payload["loai"], len(sent), len(skipped), len(failed))
        return info

    async def handle_reply(self, agent_name: str, arg: str, writer: asyncio.StreamWriter):
        """(Vi) Nhận REPLY từ tác tử: gắn tên máy gửi rồi đẩy vào khung chat của Manager."""
        text, err = parse_reply(arg)
        if err:
            await self.send_safe(writer, encode_line(f"ERR|4|{err}"))
            return
        self.push_ui("AGENT_REPLY", {
            "may": agent_name, "raw": arg, "noi_dung": text,
            "time": datetime.now().strftime("%H:%M:%S"),
        })
        logging.info("REPLY từ %s: %s", agent_name, text)

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        if len(self.writers) + len(self.chat_writers) >= self.max_clients:
            writer.write(encode_line("ERR|4|Server đã đạt giới hạn kết nối"))
            await writer.drain()
            writer.close()
            return

        logging.info("Kết nối TCP mới từ %s", peer)
        buf = b""
        agent_name: str | None = None

        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                buf += chunk
                lines, buf = split_lines(buf, strict=True)
                for line in lines:
                    if not line.strip():
                        continue
                    agent_name = await self.dispatch_line(line, peer, writer, agent_name)
        except (ValueError, UnicodeDecodeError) as exc:
            logging.warning("Dữ liệu hỏng từ %s: %s", peer, exc)
            await self.send_safe(writer, encode_line(f"ERR|4|{exc}"))
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            await self.cleanup_connection(peer, writer, agent_name)

    async def dispatch_line(self, line: str, peer: tuple, writer: asyncio.StreamWriter, agent_name: str | None):
        cmd, arg = parse_cmd(line)

        # 1. Nhóm lệnh kế thừa phòng chat BT7
        if cmd in ("LOGIN", "MSG", "WHO", "QUIT") or (cmd == "PING" and agent_name is None):
            if cmd == "LOGIN":
                self.chat_writers[peer] = writer
            replies = self.chat_state.handle_line(line, peer)
            for msg, target_peer in replies:
                w = self.chat_writers.get(target_peer)
                if w:
                    await self.send_safe(w, encode_line(msg))
                if msg.startswith("FROM|") or msg.startswith("SYS|"):
                    self.push_ui("CHAT_LOG", {"text": msg})
            return agent_name

        # 2. Nhóm lệnh LTM20
        if cmd == "HELLO":
            try:
                info = parse_json_arg(arg)
            except Exception:
                await self.send_safe(writer, encode_line("ERR|4|HELLO sai định dạng JSON"))
                return agent_name

            raw_name = str(info.get("may", ""))
            name, err = validate_name(raw_name)
            if err:
                await self.send_safe(writer, encode_line(err))
                return agent_name

            # Tối ưu reconnect nhanh: nếu cùng máy kết nối lại trước 15s -> thay socket cũ
            old = self.agents.get(name)
            if old and old.get("writer") and old["writer"] is not writer:
                old_w = old["writer"]
                self.writers.pop(old_w, None)
                if not old_w.is_closing():
                    old_w.close()

            self.agents[name] = {
                "may": name,
                "info": info,
                "writer": writer,
                "last_seen": time.monotonic(),
                "status": "online",
            }
            self.writers[writer] = name
            await self.send_safe(writer, encode_line(f"OK|Chào {name}"))
            self.push_ui("AGENT_UPDATE", {"may": name, "status": "online", "info": info})
            logging.info("Tác tử %s đã đăng ký (%s)", name, peer)
            return name

        # Mọi lệnh nghiệp vụ LTM20 sau đây yêu cầu đã HELLO
        if agent_name is None:
            await self.send_safe(writer, encode_line("ERR|3|Chưa gửi HELLO"))
            return None

        if cmd == "STATUS":
            try:
                st = parse_json_arg(arg)
            except Exception:
                await self.send_safe(writer, encode_line("ERR|4|STATUS sai định dạng JSON"))
                return agent_name
            entry = self.agents.get(agent_name)
            if entry:
                entry["last_seen"] = time.monotonic()
                entry["status"] = "online"
                entry["last_status"] = st
                self.push_ui("AGENT_UPDATE", {"may": agent_name, "status": "online", "telemetry": st})
            return agent_name

        if cmd == "REPLY":
            await self.handle_reply(agent_name, arg, writer)
            return agent_name

        if cmd == "RESULT":
            # TODO (Hưng - RUN/RESULT): Hoàn tất Future tương ứng trong self.pending_runs
            self.push_ui("CMD_RESULT", {"may": agent_name, "raw": arg})
            return agent_name

        if cmd == "FILE_ACK":
            # TODO (Hậu - FILE): Cập nhật trạng thái nhận tệp lên UI
            self.push_ui("FILE_ACK", {"may": agent_name, "raw": arg})
            return agent_name

        await self.send_safe(writer, encode_line("ERR|4|Lệnh không hợp lệ"))
        return agent_name

    async def cleanup_connection(self, peer: tuple, writer: asyncio.StreamWriter, agent_name: str | None):
        self.writers.pop(writer, None)
        if peer in self.chat_writers:
            self.chat_writers.pop(peer, None)
            for msg, target_peer in self.chat_state.do_quit(peer):
                w = self.chat_writers.get(target_peer)
                if w:
                    await self.send_safe(w, encode_line(msg))
        if agent_name and agent_name in self.agents:
            if self.agents[agent_name].get("writer") is writer:
                self.agents[agent_name]["status"] = "offline"
                self.agents[agent_name]["writer"] = None
                self.push_ui("AGENT_UPDATE", {"may": agent_name, "status": "offline"})
                logging.info("Tác tử %s đã ngắt kết nối", agent_name)
        if not writer.is_closing():
            writer.close()

    async def reap_heartbeat_loop(self):
        """Quét mỗi 2 giây: đánh dấu Xám (offline) nếu quá 15 giây không có STATUS."""
        while True:
            await asyncio.sleep(2.0)
            now = time.monotonic()
            for name, entry in self.agents.items():
                if entry["status"] == "online" and (now - entry["last_seen"] > HEARTBEAT_TIMEOUT):
                    entry["status"] = "offline"
                    self.push_ui("AGENT_UPDATE", {"may": name, "status": "offline"})
                    logging.warning("Tác tử %s mất nhịp tim (>%.0fs)", name, HEARTBEAT_TIMEOUT)


async def run_server_async(host: str, port: int, udp_port: int, ui_queue: queue.Queue, stop_event: threading.Event,
                           bridge: dict | None = None):
    core = ManagerCore(ui_queue=ui_queue)
    loop = asyncio.get_running_loop()
    if bridge is not None:  # cho giao diện (luồng tkinter) gọi send_notice() sang vòng lặp asyncio
        bridge["core"], bridge["loop"] = core, loop

    # Đọc tên phòng từ config_room.json (nếu có)
    room_name = "PhongMay_A101"
    if os.path.exists("config_room.json"):
        try:
            with open("config_room.json", "r", encoding="utf-8") as f:
                room_name = json.load(f).get("room_name", room_name)
        except Exception:
            pass

    tcp_server = await asyncio.start_server(core.handle_client, host, port)
    udp_transport, _ = await loop.create_datagram_endpoint(
        lambda: UdpDiscoveryProtocol(room_name, port),
        local_addr=(host, udp_port),
    )
    reaper_task = asyncio.create_task(core.reap_heartbeat_loop())
    logging.info("Manager Server chạy TCP %s:%d | UDP Discovery :%d", host, port, udp_port)

    try:
        while not stop_event.is_set():
            await asyncio.sleep(0.3)
    finally:
        reaper_task.cancel()
        udp_transport.close()
        tcp_server.close()
        await tcp_server.wait_closed()
        logging.info("Đã dừng Manager Server.")


def main():
    parser = argparse.ArgumentParser(description="LTM20 Manager Server - Nhóm 04")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_TCP_PORT)
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT)
    parser.add_argument("--nogui", action="store_true", help="Chạy không giao diện để test")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(threadName)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    ui_queue: queue.Queue = queue.Queue()
    stop_event = threading.Event()

    if args.nogui:
        try:
            asyncio.run(run_server_async(args.host, args.port, args.udp_port, ui_queue, stop_event))
        except KeyboardInterrupt:
            stop_event.set()
            logging.info("Nhận Ctrl+C, đang dừng server...")
        return

    # Chạy asyncio ở luồng phụ, tkinter ở luồng chính
    from manager_ui import start_manager_ui

    bridge: dict = {}

    def send_cb(targets, noi_dung, loai="notice"):
        """Giao diện gọi hàm này để gửi NOTICE/chat; trả None nếu server chưa sẵn sàng."""
        core, loop = bridge.get("core"), bridge.get("loop")
        if core is None or loop is None:
            return None
        return asyncio.run_coroutine_threadsafe(core.send_notice(targets, noi_dung, loai=loai), loop)

    net_thread = threading.Thread(
        target=lambda: asyncio.run(run_server_async(args.host, args.port, args.udp_port, ui_queue, stop_event, bridge)),
        name="AsyncioServerThread",
        daemon=True,
    )
    net_thread.start()
    try:
        start_manager_ui(ui_queue=ui_queue, stop_event=stop_event, send_cb=send_cb)
    except KeyboardInterrupt:
        stop_event.set()


if __name__ == "__main__":
    main()
