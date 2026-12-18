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
import re
import threading
import time
import uuid
from datetime import datetime

from chat_logic import ChatRoomState, validate_name
from file_transfer import build_file_message, read_small_file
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

# --- RUN / RESULT (Hưng) ---
RUN_DEFAULT_TIMEOUT = 10.0   # giây, timeout mặc định của một lệnh từ xa
RUN_MAX_TIMEOUT = 120.0      # giây, trần timeout (khớp remote_cmd.MAX_TIMEOUT)
RUN_GRACE = 3.0              # giây chờ thêm ở Server để ERR|7 của Agent kịp về trước
_ERR_YC_RE = re.compile(r"\(ma_yc=([^)\s]+)\)\s*$")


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
        self.write_locks: dict[asyncio.StreamWriter, asyncio.Lock] = {}
        self.chat_writers: dict[tuple, asyncio.StreamWriter] = {}

        # RUN/RESULT (Hưng): ma_yc -> Future chờ kết quả; ma_yc -> tên máy được giao việc
        self.pending_runs: dict[str, asyncio.Future] = {}
        self.pending_owner: dict[str, str] = {}
        self.run_grace = RUN_GRACE

        # (Hậu - FILE) Mỗi writer một khóa để khung tệp không bị tin khác chen vào
        self.send_locks: dict[asyncio.StreamWriter, asyncio.Lock] = {}

    def push_ui(self, event_type: str, payload: dict):
        """Đẩy sự kiện an toàn sang hàng đợi cho giao diện tkinter."""
        self.ui_queue.put((event_type, payload))

    async def send_safe(self, writer: asyncio.StreamWriter, raw: bytes):
        """Gửi dữ liệu an toàn qua StreamWriter có khóa tránh trộn byte."""
        if writer.is_closing():
            return
        lock = self.write_locks.setdefault(writer, asyncio.Lock())
        async with lock:
            if writer.is_closing():
                return
            writer.write(raw)
            await writer.drain()

    async def shutdown_all(self):
        """Báo tắt và đóng gọn toàn bộ kết nối đang mở khi dừng server."""
        all_writers = set(self.writers.keys()) | set(self.chat_writers.values())
        for w in list(all_writers):
            try:
                if not w.is_closing():
                    await self.send_safe(w, encode_line("SYS|Server đang tắt"))
                    w.close()
            except OSError:
                pass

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
                writer.close()
                report(may, f"Lỗi gửi: {exc or 'quá thời gian'}")

        await asyncio.gather(*(send_one(m) for m in targets))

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
        self.write_locks[writer] = asyncio.Lock()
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

        if cmd == "PING":
            await self.send_safe(writer, encode_line(f"PONG|{arg}"))
            return agent_name

        # 1. Nhóm lệnh kế thừa phòng chat BT7
        if cmd in ("LOGIN", "MSG", "WHO", "QUIT"):
            if cmd == "LOGIN":
                self.chat_writers[peer] = writer
            replies = self.chat_state.handle_line(line, peer)
            for msg, target_peer in replies:
                w = self.chat_writers.get(target_peer) or (writer if target_peer == peer else None)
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

            dia_trong = info.get("dia_trong")
            if dia_trong is not None and (
                isinstance(dia_trong, bool) or not isinstance(dia_trong, (int, float)) or dia_trong < 0
            ):
                await self.send_safe(writer, encode_line("ERR|2|Dung lượng đĩa trong HELLO không hợp lệ"))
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
                "focus_locked": False,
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

            uptime = st.get("uptime")
            if uptime is not None and (isinstance(uptime, bool) or not isinstance(uptime, int) or uptime < 0):
                await self.send_safe(writer, encode_line("ERR|2|uptime trong STATUS không hợp lệ"))
                return agent_name

            dia_trong = st.get("dia_trong")
            if dia_trong is not None and (
                isinstance(dia_trong, bool) or not isinstance(dia_trong, (int, float)) or dia_trong < 0
            ):
                await self.send_safe(writer, encode_line("ERR|2|dia_trong trong STATUS không hợp lệ"))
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
            self.handle_run_result(agent_name, arg)
            return agent_name

        if cmd == "ERR":
            # Agent báo lỗi cho một yêu cầu RUN (ERR|6 / ERR|7 ...). Tuyệt đối không
            # trả lời lại ERR để tránh vòng lặp ERR qua lại giữa hai bên.
            self.handle_agent_error(agent_name, arg)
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

    async def set_focus_lock(self, targets, locked: bool, message: str = "VUI LÒNG TẬP TRUNG LÊN BẢNG") -> dict:
        """(Mở rộng) Bật/tắt chế độ Tập trung lên bảng trên các máy online."""
        if targets == "all":
            target_names = [m for m, e in self.agents.items() if e.get("status") == "online"]
        else:
            target_names = list(targets or [])

        cmd = "FOCUS_LOCK" if locked else "FOCUS_UNLOCK"
        payload = {"noi_dung": message} if locked else {}
        raw = encode_cmd(cmd, payload)

        sent = []
        for may in target_names:
            entry = self.agents.get(may)
            w = entry.get("writer") if entry else None
            if entry and entry.get("status") == "online" and w and not w.is_closing():
                try:
                    await self.send_safe(w, raw)
                    entry["focus_locked"] = locked
                    sent.append(may)
                except OSError:
                    pass
        return {"ok": True, "locked": locked, "sent": sent}

    async def cleanup_connection(self, peer: tuple, writer: asyncio.StreamWriter, agent_name: str | None):
        self.writers.pop(writer, None)
        self.write_locks.pop(writer, None)
        if peer in self.chat_writers:
            self.chat_writers.pop(peer, None)
            for msg, target_peer in self.chat_state.do_quit(peer):
                w = self.chat_writers.get(target_peer)
                if w:
                    await self.send_safe(w, encode_line(msg))
        if agent_name and agent_name in self.agents:
            if self.agents[agent_name].get("writer") is writer:
                self.fail_pending_runs(agent_name, "Máy ngắt kết nối khi đang chạy lệnh")
                was_locked = self.agents[agent_name].get("focus_locked", False)
                self.agents[agent_name]["status"] = "offline"
                self.agents[agent_name]["writer"] = None
                self.agents[agent_name]["focus_locked"] = False
                self.push_ui("AGENT_UPDATE", {"may": agent_name, "status": "offline"})
                if was_locked:
                    self.push_ui("FOCUS_ALERT", {
                        "may": agent_name,
                        "msg": f"CẢNH BÁO: Máy {agent_name} vừa tắt tác tử trong lúc đang khóa tập trung!",
                    })
                logging.info("Tác tử %s đã ngắt kết nối", agent_name)
        if not writer.is_closing():
            writer.close()

    # ------------------------------------------------------------------
    # RUN / RESULT - chạy lệnh từ xa song song (Hưng)
    # ------------------------------------------------------------------

    def _resolve_run(self, ma_yc: str, result: dict) -> bool:
        """Hoàn tất Future của ma_yc nếu còn chờ. Trả về True nếu có Future được hoàn tất."""
        fut = self.pending_runs.get(ma_yc)
        if fut is None or fut.done():
            return False
        fut.set_result(result)
        return True

    def handle_run_result(self, agent_name: str, arg: str) -> None:
        """Nhận RESULT|{ma_yc, ma_thoat, dau_ra} từ Agent và đánh thức Future tương ứng."""
        try:
            data = parse_json_arg(arg)
        except Exception:
            logging.warning("RESULT sai JSON từ %s", agent_name)
            return
        ma_yc = data.get("ma_yc")
        if not isinstance(ma_yc, str) or ma_yc not in self.pending_runs:
            logging.warning("RESULT không khớp yêu cầu nào từ %s (ma_yc=%r)", agent_name, ma_yc)
            return
        if self.pending_owner.get(ma_yc) != agent_name:
            # Máy khác không được trả lời thay cho máy được giao việc
            logging.warning("%s gửi RESULT cho yêu cầu của máy khác (ma_yc=%s)", agent_name, ma_yc)
            return
        ma_thoat = data.get("ma_thoat")
        dau_ra = data.get("dau_ra", "")
        self._resolve_run(ma_yc, {
            "may": agent_name,
            "ma_yc": ma_yc,
            "trang_thai": "OK" if ma_thoat == 0 else "EXIT",
            "ma_thoat": ma_thoat if isinstance(ma_thoat, int) else None,
            "dau_ra": dau_ra if isinstance(dau_ra, str) else str(dau_ra),
        })

    def handle_agent_error(self, agent_name: str, arg: str) -> None:
        """Nhận ERR|<mã>|<nội dung> (ma_yc=...) từ Agent; nếu thuộc một RUN thì hoàn tất Future."""
        code, _, message = arg.partition("|")
        m = _ERR_YC_RE.search(message)
        if not m:
            logging.warning("Agent %s báo lỗi: ERR|%s", agent_name, arg)
            return
        ma_yc = m.group(1)
        message = message[:m.start()].rstrip()
        if self.pending_owner.get(ma_yc) != agent_name:
            logging.warning("Agent %s báo lỗi cho yêu cầu không phải của nó (ma_yc=%s)", agent_name, ma_yc)
            return
        self._resolve_run(ma_yc, {
            "may": agent_name,
            "ma_yc": ma_yc,
            "trang_thai": f"ERR {code}",
            "ma_thoat": None,
            "dau_ra": f"ERR|{code}|{message}",
        })

    def fail_pending_runs(self, agent_name: str, reason: str) -> None:
        """Máy ngắt kết nối: kết thúc ngay các RUN đang chờ máy đó thay vì chờ hết timeout."""
        for ma_yc, owner in list(self.pending_owner.items()):
            if owner == agent_name:
                self._resolve_run(ma_yc, {
                    "may": agent_name,
                    "ma_yc": ma_yc,
                    "trang_thai": "MẤT KẾT NỐI",
                    "ma_thoat": None,
                    "dau_ra": reason,
                })

    async def _run_on_one_agent(self, may: str, ma_lenh: str, timeout: float) -> dict:
        """Gửi RUN tới một máy và chờ RESULT/ERR, tối đa `timeout + run_grace` giây."""
        entry = self.agents.get(may)
        writer = entry.get("writer") if entry else None
        if not entry or entry.get("status") != "online" or writer is None or writer.is_closing():
            result = {"may": may, "ma_yc": "", "trang_thai": "OFFLINE", "ma_thoat": None,
                      "dau_ra": "Máy không trực tuyến"}
            self.push_ui("CMD_RESULT", result)
            return result

        ma_yc = uuid.uuid4().hex[:12]  # duy nhất cho từng máy, từng lần chạy
        fut = asyncio.get_running_loop().create_future()
        self.pending_runs[ma_yc] = fut
        self.pending_owner[ma_yc] = may
        try:
            payload = {"ma_lenh": ma_lenh, "ma_yc": ma_yc, "timeout": timeout}
            try:
                async with asyncio.timeout(timeout + self.run_grace):
                    await self.send_safe(writer, encode_cmd("RUN", payload))
                    result = await fut
            except TimeoutError:
                result = {"may": may, "ma_yc": ma_yc, "trang_thai": "ERR 7", "ma_thoat": None,
                          "dau_ra": f"ERR|7|Quá {timeout:g}s không nhận được kết quả"}
            except (ConnectionError, OSError) as exc:
                result = {"may": may, "ma_yc": ma_yc, "trang_thai": "LỖI GỬI", "ma_thoat": None,
                          "dau_ra": f"Không gửi được RUN: {exc}"}
        finally:
            self.pending_runs.pop(ma_yc, None)
            self.pending_owner.pop(ma_yc, None)
        self.push_ui("CMD_RESULT", result)
        return result

    async def run_command_on_agents(self, targets, ma_lenh: str, timeout: float = RUN_DEFAULT_TIMEOUT) -> dict[str, dict]:
        """
        Chạy mã lệnh `ma_lenh` song song trên các máy `targets` (danh sách tên máy;
        None hoặc rỗng = tất cả máy đang online) và gom kết quả.

        Mỗi máy có ma_yc riêng + Future riêng, bọc trong asyncio.timeout, và được chạy
        bằng asyncio.gather(..., return_exceptions=True) nên máy treo/chậm/lỗi không
        chặn các máy khác. Trả về {tên máy: {"trang_thai", "ma_thoat", "dau_ra", ...}}.
        Mỗi kết quả cũng được đẩy ngay vào ui_queue dưới dạng sự kiện "CMD_RESULT".
        """
        if not isinstance(ma_lenh, str) or not ma_lenh.strip():
            raise ValueError("ma_lenh không hợp lệ")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (0 < timeout <= RUN_MAX_TIMEOUT):
            raise ValueError(f"timeout phải trong khoảng (0, {RUN_MAX_TIMEOUT:g}] giây")

        if not targets:
            names = [n for n, e in self.agents.items() if e.get("status") == "online"]
        else:
            names = list(dict.fromkeys(targets))  # bỏ trùng, giữ thứ tự

        self.push_ui("CMD_START", {"ma_lenh": ma_lenh, "so_may": len(names), "may": names})
        outcomes = await asyncio.gather(
            *(self._run_on_one_agent(n, ma_lenh, float(timeout)) for n in names),
            return_exceptions=True,
        )
        results: dict[str, dict] = {}
        for name, out in zip(names, outcomes):
            if isinstance(out, BaseException):
                out = {"may": name, "ma_yc": "", "trang_thai": "LỖI", "ma_thoat": None,
                       "dau_ra": f"Lỗi nội bộ: {out!r}"}
                self.push_ui("CMD_RESULT", out)
            results[name] = out
        self.push_ui("CMD_DONE", {"ma_lenh": ma_lenh, "so_may": len(names)})
        return results

    async def reap_heartbeat_loop(self):
        """Quét mỗi 2 giây: đánh dấu Xám (offline) nếu quá 15 giây không có STATUS."""
        while True:
            await asyncio.sleep(2.0)
            now = time.monotonic()
            for name, entry in self.agents.items():
                if entry["status"] == "online" and (now - entry["last_seen"] > HEARTBEAT_TIMEOUT):
                    was_locked = entry.get("focus_locked", False)
                    entry["status"] = "offline"
                    entry["focus_locked"] = False
                    self.push_ui("AGENT_UPDATE", {"may": name, "status": "offline"})
                    if was_locked:
                        self.push_ui("FOCUS_ALERT", {
                            "may": name,
                            "msg": f"CẢNH BÁO: Máy {name} mất liên lạc trong lúc đang khóa tập trung!",
                        })
                    logging.warning("Tác tử %s mất nhịp tim (>%.0fs)", name, HEARTBEAT_TIMEOUT)


class ManagerBridge:
    """
    Cầu nối cho giao diện tkinter (luồng chính) gọi vào ManagerCore (luồng asyncio).
    Hỗ trợ cả truy cập dạng thuộc tính (Hưng) và dạng dict (Hậu: bridge['core'], bridge['loop']).
    """

    def __init__(self):
        self.core: ManagerCore | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    def __contains__(self, key: str) -> bool:
        return getattr(self, key, None) is not None

    def __getitem__(self, key: str):
        val = getattr(self, key, None)
        if val is None:
            raise KeyError(key)
        return val

    def run_command(self, targets, ma_lenh: str, timeout: float = RUN_DEFAULT_TIMEOUT):
        """Không chặn: trả về concurrent.futures.Future; kết quả từng máy về qua ui_queue."""
        if self.core is None or self.loop is None:
            raise RuntimeError("Server chưa sẵn sàng")
        return asyncio.run_coroutine_threadsafe(
            self.core.run_command_on_agents(targets, ma_lenh, timeout), self.loop
        )


async def run_server_async(host: str, port: int, udp_port: int, ui_queue: queue.Queue,
                           stop_event: threading.Event, bridge: "ManagerBridge | dict | None" = None):
    core = ManagerCore(ui_queue=ui_queue)
    loop = asyncio.get_running_loop()
    if bridge is not None:
        if isinstance(bridge, dict):
            bridge.update(loop=loop, core=core)
        else:
            bridge.core, bridge.loop = core, loop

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
        await core.shutdown_all()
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
    bridge = ManagerBridge()

    if args.nogui:
        try:
            asyncio.run(run_server_async(args.host, args.port, args.udp_port, ui_queue, stop_event, bridge))
        except KeyboardInterrupt:
            stop_event.set()
            logging.info("Nhận Ctrl+C, đang dừng server...")
        return

    # Chạy asyncio ở luồng phụ, tkinter ở luồng chính
    from manager_ui import start_manager_ui

    bridge = ManagerBridge()

    def send_cb(targets, noi_dung, loai="notice"):
        """Giao diện gọi hàm này để gửi NOTICE/chat; trả None nếu server chưa sẵn sàng."""
        if bridge.core is None or bridge.loop is None:
            return None
        return asyncio.run_coroutine_threadsafe(bridge.core.send_notice(targets, noi_dung, loai=loai), bridge.loop)

    net_thread = threading.Thread(
        target=lambda: asyncio.run(run_server_async(args.host, args.port, args.udp_port, ui_queue, stop_event, bridge)),
        name="AsyncioServerThread",
        daemon=True,
    )
    net_thread.start()
    try:
        start_manager_ui(ui_queue=ui_queue, stop_event=stop_event, bridge=bridge, send_cb=send_cb)
    except KeyboardInterrupt:
        stop_event.set()


if __name__ == "__main__":
    main()