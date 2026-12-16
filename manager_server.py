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

from chat_logic import ChatRoomState, validate_name
from file_transfer import build_file_message, read_small_file
from protocol import (
    MAX_LINE,
    encode_cmd,
    encode_line,
    parse_cmd,
    parse_json_arg,
    split_lines,
)

DEFAULT_TCP_PORT = 9004
DEFAULT_UDP_PORT = 8004
HEARTBEAT_TIMEOUT = 15.0  # Quá 15s không có STATUS -> mất liên lạc (màu xám)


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

        # (Hậu - FILE) Mỗi writer một khóa để khung tệp không bị tin khác chen vào
        self.send_locks: dict[asyncio.StreamWriter, asyncio.Lock] = {}

    def push_ui(self, event_type: str, payload: dict):
        """Đẩy sự kiện an toàn sang hàng đợi cho giao diện tkinter."""
        self.ui_queue.put((event_type, payload))

    async def send_safe(self, writer: asyncio.StreamWriter, raw: bytes):
        """Gửi dữ liệu an toàn qua StreamWriter."""
        async with self.send_locks.setdefault(writer, asyncio.Lock()):
            if writer.is_closing():
                return
            writer.write(raw)
            await writer.drain()

    async def send_file(self, targets: list[str], path: str, timeout: float = 30.0):
        """(Hậu - FILE) Gửi một tệp nhỏ tới nhiều máy song song."""
        def report(may: str, text: str):
            self.push_ui("FILE_STATUS", {"may": may, "text": text})

        try:
            name, data = await asyncio.to_thread(read_small_file, path)
            message = build_file_message(name, data)
        except (OSError, ValueError) as exc:
            for may in targets:
                report(may, f"Lỗi: {exc}")
            return

        async def send_one(may: str):
            entry = self.agents.get(may)
            writer = entry.get("writer") if entry else None
            if writer is None or writer.is_closing():
                report(may, "Lỗi: máy không trực tuyến")
                return
            try:
                async with asyncio.timeout(timeout):
                    await self.send_safe(writer, message)
                report(may, "Đã gửi, chờ FILE_ACK...")
            except (TimeoutError, OSError) as exc:
                writer.close()  # luồng có thể đang dở khung -> bắt agent kết nối lại
                report(may, f"Lỗi gửi: {exc or 'quá thời gian'}")

        await asyncio.gather(*(send_one(m) for m in targets))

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
            # TODO (Vi - NOTICE/REPLY): Chuyển tiếp REPLY lên UI chat 2 chiều
            self.push_ui("AGENT_REPLY", {"may": agent_name, "raw": arg})
            return agent_name

        if cmd == "RESULT":
            # TODO (Hưng - RUN/RESULT): Hoàn tất Future tương ứng trong self.pending_runs
            self.push_ui("CMD_RESULT", {"may": agent_name, "raw": arg})
            return agent_name

        if cmd == "FILE_ACK":
            # TODO (Hậu - FILE): Cập nhật trạng thái nhận tệp lên UI
            self.push_ui("FILE_ACK", {"may": agent_name, "raw": arg})
            return agent_name

        if cmd == "ERR":
            # Agent báo lỗi (ERR|6, ERR|7, ERR|8): chuyển lên UI, không trả lời lại
            logging.warning("Tác tử %s báo lỗi: %s", agent_name, arg)
            self.push_ui("AGENT_ERR", {"may": agent_name, "raw": arg})
            return agent_name

        await self.send_safe(writer, encode_line("ERR|4|Lệnh không hợp lệ"))
        return agent_name

    async def cleanup_connection(self, peer: tuple, writer: asyncio.StreamWriter, agent_name: str | None):
        self.writers.pop(writer, None)
        self.send_locks.pop(writer, None)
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
    if bridge is not None:
        bridge.update(loop=loop, core=core)  # cho giao diện gọi được vào server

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
    net_thread = threading.Thread(
        target=lambda: asyncio.run(run_server_async(args.host, args.port, args.udp_port, ui_queue, stop_event, bridge)),
        name="AsyncioServerThread",
        daemon=True,
    )
    net_thread.start()
    try:
        start_manager_ui(ui_queue=ui_queue, stop_event=stop_event, bridge=bridge)
    except KeyboardInterrupt:
        stop_event.set()


if __name__ == "__main__":
    main()
