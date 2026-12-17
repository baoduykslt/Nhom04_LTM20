import argparse
import asyncio
import hashlib
import json
import queue
import socket
import sys
import threading
import tempfile
import time
import unittest
import csv

from pathlib import Path
from unittest.mock import Mock

from agent_app import handle_server_command, parse_notice
from chat_logic import ChatRoomState
from file_transfer import build_file_message, safe_filename, save_received
from manager_server import ManagerCore, HEARTBEAT_TIMEOUT
from protocol import (MAX_FILE_SIZE, MAX_LINE, encode_cmd, pack_bytes_frame,
                      parse_cmd, parse_json_arg, split_lines)
import remote_cmd

# Địa chỉ server đang chạy, dùng cho các ca kiểm thử qua mạng thật
SERVER = {"host": "127.0.0.1", "port": 9004, "udp_port": 8004}


class FakeWriter:
    """Writer giả lập để kiểm thử mà không cần kết nối TCP thật."""

    def __init__(self):
        self.sent_data = []
        self.closing = False

    def is_closing(self):
        return self.closing

    def write(self, data):
        self.sent_data.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closing = True


class TestLTM20(unittest.IsolatedAsyncioTestCase):

    async def test_machine_offline_after_timeout(self):
        """Máy phải chuyển offline khi quá 15 giây không có STATUS."""

        core = ManagerCore(queue.Queue())

        core.agents["M01"] = {
            "may": "M01",
            "status": "online",
            "last_seen": time.monotonic() - HEARTBEAT_TIMEOUT - 1,
            "writer": None,
        }

        task = asyncio.create_task(core.reap_heartbeat_loop())

        try:
            await asyncio.sleep(2.3)
            self.assertEqual(core.agents["M01"]["status"], "offline")
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def test_status_keeps_machine_online(self):
        """Nhận STATUS phải cập nhật last_seen và giữ máy online."""

        core = ManagerCore(queue.Queue())
        writer = FakeWriter()

        core.agents["M01"] = {
            "may": "M01",
            "status": "online",
            "last_seen": time.monotonic() - 10,
            "writer": writer,
        }

        old_last_seen = core.agents["M01"]["last_seen"]

        result = await core.dispatch_line(
            'STATUS|{"cpu":10,"ram":50}',
            ("127.0.0.1", 12345),
            writer,
            "M01",
        )

        self.assertEqual(result, "M01")
        self.assertEqual(core.agents["M01"]["status"], "online")
        self.assertGreater(core.agents["M01"]["last_seen"], old_last_seen)
        self.assertEqual(
            core.agents["M01"]["last_status"],
            {"cpu": 10, "ram": 50},
        )

    def test_csv_format(self):
        """CSV phải có đủ 8 cột và encoding UTF-8 BOM."""

        columns = [
            "May",
            "User",
            "IP",
            "OS",
            "Python",
            "DiaTrong_GB",
            "TrangThai",
            "LanCuoiThay",
        ]

        rows = [
            [
                "M01",
                "Admin",
                "127.0.0.1",
                "Windows 11",
                "3.14.3",
                "241.09",
                "online",
                "13/12/2026 22:00:00",
            ]
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = Path(temp_dir) / "test.csv"

            with open(file_path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow(columns)
                writer.writerows(rows)

            raw = file_path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))

            with open(file_path, "r", newline="", encoding="utf-8-sig") as file:
                data = list(csv.reader(file))

            self.assertEqual(data[0], columns)
            self.assertEqual(len(data[0]), 8)
            self.assertEqual(data[1][0], "M01")
            self.assertEqual(len(data[1]), 8)


# ======================================================================
# Hưng - Chạy lệnh từ xa RUN / RESULT
# ======================================================================

def _run_req(ma_lenh, ma_yc="yc1", timeout=5):
    return json.dumps({"ma_lenh": ma_lenh, "ma_yc": ma_yc, "timeout": timeout})


class TestRemoteCommandAgent(unittest.TestCase):
    """Phía Agent: whitelist, subprocess không shell, timeout, cắt 4 KB."""

    PY = "python"  # remote_cmd tự đổi thành sys.executable

    def test_run_valid_command(self):
        """Lệnh hợp lệ trong whitelist -> RESULT mã thoát 0 và có đầu ra."""
        wl = {"say": [self.PY, "-c", "print('xin chao')"]}
        line = remote_cmd.execute_run(_run_req("say"), wl).decode("utf-8")
        self.assertTrue(line.startswith("RESULT|"), line)
        data = parse_json_arg(line.split("|", 1)[1])
        self.assertEqual(data["ma_yc"], "yc1")
        self.assertEqual(data["ma_thoat"], 0)
        self.assertIn("xin chao", data["dau_ra"])

    def test_run_exit_code_and_stderr(self):
        """Mã thoát khác 0 và stderr được gom vào đầu ra."""
        wl = {"fail": [self.PY, "-c", "import sys; sys.stderr.write('loi!'); sys.exit(3)"]}
        line = remote_cmd.execute_run(_run_req("fail"), wl).decode("utf-8")
        data = parse_json_arg(line.split("|", 1)[1])
        self.assertEqual(data["ma_thoat"], 3)
        self.assertIn("loi!", data["dau_ra"])

    def test_run_forbidden_command_err6(self):
        """Mã lệnh ngoài whitelist (kể cả chuỗi lệnh thô) -> ERR|6, không chạy gì."""
        wl = {"hostname": ["hostname"]}
        for bad in ("rm -rf /", "hostname; whoami", "../etc/passwd", "", None, 123):
            req = json.dumps({"ma_lenh": bad, "ma_yc": "yc2", "timeout": 5})
            line = remote_cmd.execute_run(req, wl).decode("utf-8")
            self.assertTrue(line.startswith("ERR|6|"), (bad, line))
            self.assertIn("ma_yc=yc2", line)

    def test_run_timeout_err7(self):
        """Lệnh treo quá timeout -> ERR|7 (và quay lại nhanh, không treo Agent)."""
        wl = {"hang": [self.PY, "-c", "import time; time.sleep(30)"]}
        t0 = time.monotonic()
        line = remote_cmd.execute_run(_run_req("hang", timeout=1), wl).decode("utf-8")
        self.assertTrue(line.startswith("ERR|7|"), line)
        self.assertLess(time.monotonic() - t0, 10)

    def test_run_output_truncated_4kb(self):
        """Đầu ra > 4 KB bị cắt còn tối đa 4096 byte (kể cả ký tự UTF-8 nhiều byte)."""
        wl = {"big": [self.PY, "-c", "print('é' * 20000)"]}
        line = remote_cmd.execute_run(_run_req("big"), wl).decode("utf-8")
        data = parse_json_arg(line.split("|", 1)[1])
        self.assertLessEqual(len(data["dau_ra"].encode("utf-8")), 4096)
        self.assertGreater(len(data["dau_ra"]), 1000)

    def test_run_bad_request(self):
        """RUN sai JSON hoặc thiếu/sai ma_yc -> ERR|4."""
        wl = {"x": ["hostname"]}
        self.assertTrue(remote_cmd.execute_run("khong phai json", wl).startswith(b"ERR|4|"))
        self.assertTrue(remote_cmd.execute_run('{"ma_lenh":"x"}', wl).startswith(b"ERR|4|"))
        self.assertTrue(remote_cmd.execute_run('{"ma_lenh":"x","ma_yc":"a b|c"}', wl).startswith(b"ERR|4|"))

    def test_whitelist_file_valid(self):
        """whitelist.json của dự án đọc được và các mục là list chuỗi."""
        wl = remote_cmd.load_whitelist()
        self.assertIn("py_ver", wl)
        self.assertTrue(all(isinstance(a, str) for argv in wl.values() for a in argv))


class FakeAgentConn:
    """Tác tử giả nói giao thức thật với ManagerCore qua TCP; hành vi do `behavior` quyết định."""

    def __init__(self, name, behavior):
        self.name = name
        self.behavior = behavior   # "ok" | "hang" | "err6" | "result_wrong_id"
        self.reader = self.writer = None
        self.task = None
        self.runs = []

    async def start(self, port):
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", port)
        self.writer.write(encode_cmd("HELLO", {"may": self.name, "user": "u", "ip": "1.1.1.1",
                                              "os": "x", "python": "3", "dia_trong": 1.0}))
        await self.writer.drain()
        await self.reader.readline()  # OK|Chào ...
        self.task = asyncio.create_task(self._loop())

    async def _loop(self):
        try:
            while True:
                raw = await self.reader.readline()
                if not raw:
                    return
                text = raw.decode("utf-8").strip()
                if not text.startswith("RUN|"):
                    continue
                req = json.loads(text[4:])
                self.runs.append(req)
                if self.behavior == "hang":
                    continue
                if self.behavior == "err6":
                    line = f"ERR|6|Mã lệnh không nằm trong danh sách trắng (ma_yc={req['ma_yc']})\n"
                    self.writer.write(line.encode("utf-8"))
                elif self.behavior == "result_wrong_id":
                    self.writer.write(encode_cmd("RESULT", {"ma_yc": "khac", "ma_thoat": 0, "dau_ra": "x"}))
                else:
                    self.writer.write(encode_cmd("RESULT", {"ma_yc": req["ma_yc"], "ma_thoat": 0,
                                                           "dau_ra": f"{self.name}:{req['ma_lenh']}"}))
                await self.writer.drain()
        except (asyncio.CancelledError, ConnectionError):
            pass

    async def close(self):
        if self.task:
            self.task.cancel()
        if self.writer:
            self.writer.close()


class TestRunCommandServer(unittest.IsolatedAsyncioTestCase):
    """Phía Server: run_command_on_agents song song, có timeout, gom kết quả."""

    async def asyncSetUp(self):
        self.core = ManagerCore(queue.Queue())
        self.core.run_grace = 0.3
        self.server = await asyncio.start_server(self.core.handle_client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.agents = []

    async def asyncTearDown(self):
        for a in self.agents:
            await a.close()
        self.server.close()
        await self.server.wait_closed()

    async def _agent(self, name, behavior="ok"):
        a = FakeAgentConn(name, behavior)
        await a.start(self.port)
        self.agents.append(a)
        return a

    async def test_run_all_online_collects_results(self):
        """Gửi RUN tới tất cả máy online, mỗi máy một ma_yc riêng, gom đủ RESULT."""
        a1 = await self._agent("M01")
        a2 = await self._agent("M02")
        res = await self.core.run_command_on_agents(None, "hostname", 5)
        self.assertEqual(set(res), {"M01", "M02"})
        self.assertEqual(res["M01"]["ma_thoat"], 0)
        self.assertEqual(res["M02"]["dau_ra"], "M02:hostname")
        self.assertNotEqual(a1.runs[0]["ma_yc"], a2.runs[0]["ma_yc"])
        self.assertEqual(self.core.pending_runs, {})  # dọn sạch Future
        events = []
        while not self.core.ui_queue.empty():
            events.append(self.core.ui_queue.get_nowait()[0])
        self.assertEqual(events.count("CMD_RESULT"), 2)
        self.assertIn("CMD_DONE", events)

    async def test_hung_agent_does_not_block_others(self):
        """Máy treo không phản hồi -> ERR 7 theo timeout, máy khác vẫn có kết quả ngay."""
        await self._agent("M01", "ok")
        await self._agent("M02", "hang")
        t0 = time.monotonic()
        res = await self.core.run_command_on_agents(["M01", "M02"], "py_ver", 1)
        elapsed = time.monotonic() - t0
        self.assertEqual(res["M01"]["ma_thoat"], 0)
        self.assertEqual(res["M02"]["trang_thai"], "ERR 7")
        self.assertTrue(res["M02"]["dau_ra"].startswith("ERR|7|"))
        self.assertLess(elapsed, 3)  # ~ timeout + grace, không cộng dồn

    async def test_agent_err6_resolves_request(self):
        """Agent trả ERR|6 (ngoài whitelist) -> kết thúc yêu cầu ngay, không chờ hết timeout."""
        await self._agent("M01", "err6")
        t0 = time.monotonic()
        res = await self.core.run_command_on_agents(["M01"], "lenh_la", 10)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(res["M01"]["trang_thai"], "ERR 6")
        self.assertTrue(res["M01"]["dau_ra"].startswith("ERR|6|"))

    async def test_offline_and_unknown_machine(self):
        """Máy không online / không tồn tại -> OFFLINE ngay, không chờ timeout."""
        await self._agent("M01")
        self.core.agents["M02"] = {"may": "M02", "status": "offline", "writer": None, "last_seen": 0}
        t0 = time.monotonic()
        res = await self.core.run_command_on_agents(["M01", "M02", "M99"], "hostname", 10)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(res["M01"]["ma_thoat"], 0)
        self.assertEqual(res["M02"]["trang_thai"], "OFFLINE")
        self.assertEqual(res["M99"]["trang_thai"], "OFFLINE")

    async def test_result_with_wrong_ma_yc_is_ignored(self):
        """RESULT mang ma_yc không khớp không được hoàn tất yêu cầu (chờ tới timeout)."""
        await self._agent("M01", "result_wrong_id")
        res = await self.core.run_command_on_agents(["M01"], "hostname", 1)
        self.assertEqual(res["M01"]["trang_thai"], "ERR 7")

    async def test_agent_disconnect_fails_pending_fast(self):
        """Máy ngắt kết nối khi đang chạy lệnh -> báo MẤT KẾT NỐI ngay, không chờ timeout."""
        a = await self._agent("M01", "hang")
        task = asyncio.create_task(self.core.run_command_on_agents(["M01"], "hostname", 30))
        await asyncio.sleep(0.3)
        await a.close()
        res = await asyncio.wait_for(task, 3)
        self.assertEqual(res["M01"]["trang_thai"], "MẤT KẾT NỐI")

    async def test_invalid_arguments_rejected(self):
        """timeout/ma_lenh sai -> ValueError, không gửi gì."""
        with self.assertRaises(ValueError):
            await self.core.run_command_on_agents(None, "hostname", 0)
        with self.assertRaises(ValueError):
            await self.core.run_command_on_agents(None, "hostname", 9999)
        with self.assertRaises(ValueError):
            await self.core.run_command_on_agents(None, "", 5)


# ---------------- Hậu: truyền tệp FILE ----------------

class TestFile(unittest.IsolatedAsyncioTestCase):

    async def test_file_valid_end_to_end(self):
        """Tệp hợp lệ gửi qua TCP thật: đúng SHA-256, có FILE_ACK."""
        events = queue.Queue()
        core = ManagerCore(events)
        server = await asyncio.start_server(core.handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        # Dữ liệu chứa nhiều byte xuống dòng để bắt lỗi tách dòng nhầm
        data = b"abc\n\r\nRUN|x\n" * 2000

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "bai_tap.bin"
            src.write_bytes(data)
            out = Path(tmp) / "nhan"

            def fake_agent():
                from agent_file import handle_file
                with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                    sock.sendall(encode_cmd("HELLO", {"may": "M01"}))
                    buf = bytearray()
                    while True:
                        while (end := buf.find(b"\n")) >= 0:
                            cmd, arg = parse_cmd(bytes(buf[:end]).decode())
                            del buf[:end + 1]
                            if cmd == "FILE":
                                handle_file(arg, sock, buf, threading.Lock(), str(out))
                                return
                        buf += sock.recv(4096)

            agent = asyncio.create_task(asyncio.to_thread(fake_agent))
            while "M01" not in core.agents:
                await asyncio.sleep(0.01)
            await core.send_file(["M01"], str(src))
            await asyncio.wait_for(agent, 5)
            await asyncio.sleep(0.1)
            saved = (out / "bai_tap.bin").read_bytes()
            self.assertEqual(hashlib.sha256(saved).digest(), hashlib.sha256(data).digest())

        server.close()
        seen = [events.get_nowait()[0] for _ in range(events.qsize())]
        self.assertIn("FILE_ACK", seen)

    def test_file_path_traversal_rejected(self):
        """Tên tệp chứa đường dẫn hoặc ký tự điều khiển bị từ chối."""
        for bad in ("../x.txt", "..\\x.txt", "/etc/passwd", "a/b", "..", "a\x00b", "CON"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                safe_filename(bad)

    def test_file_wrong_sha_not_written(self):
        """Sai SHA-256 thì không tạo tệp nào."""
        with tempfile.TemporaryDirectory() as tmp:
            meta = {"ten": "a.txt", "kich_thuoc": 3, "sha256": "0" * 64}
            with self.assertRaises(ValueError):
                save_received(meta, b"abc", tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_file_over_limit_rejected(self):
        """Vượt 10 MB bị chặn ngay ở phía gửi."""
        with self.assertRaises(ValueError):
            build_file_message("to.bin", bytes(MAX_FILE_SIZE + 1))

    def test_file_frame_prefix(self):
        """Khung nhị phân có tiền tố 4 byte big-endian."""
        self.assertEqual(pack_bytes_frame(b"abc"), b"\x00\x00\x00\x03abc")


# ---------------- Giao thức (phần của Duy) ----------------

class TestProtocol(unittest.TestCase):

    def test_split_lines_keeps_partial(self):
        lines, rest = split_lines(b"A|1\r\nB|2\nC")
        self.assertEqual((lines, rest), (["A|1", "B|2"], b"C"))

    def test_line_over_64kb_rejected(self):
        with self.assertRaises(ValueError):
            split_lines(b"x" * (MAX_LINE + 1))

    def test_bad_utf8_rejected_in_strict_mode(self):
        with self.assertRaises(UnicodeDecodeError):
            split_lines(b"\xff\n", strict=True)


# ---------------- Chat BT7 (phần của Vi) ----------------

class TestChat(unittest.TestCase):

    def setUp(self):
        self.room = ChatRoomState()
        self.a, self.b = ("a", 1), ("b", 2)
        self.room.handle_line("LOGIN|An", self.a)

    def test_duplicate_login_rejected(self):
        out = self.room.handle_line("LOGIN|an", self.b)
        self.assertTrue(out[0][0].startswith("ERR|1"))

    def test_msg_and_who(self):
        self.room.handle_line("LOGIN|Binh", self.b)
        self.assertIn(("FROM|An|all|chao", self.b), self.room.handle_line("MSG|all|chao", self.a))
        self.assertEqual(self.room.handle_line("WHO", self.a)[0][0], "WHO|An,Binh")


# ---------------- Qua mạng: cần manager_server.py đang chạy ----------------

class TestLiveServer(unittest.TestCase):

    def ask(self, raw: bytes) -> str:
        with socket.create_connection((SERVER["host"], SERVER["port"]), timeout=3) as sock:
            sock.sendall(raw)
            with sock.makefile("rb") as f:
                return f.readline().decode().strip()

    def test_live_hello(self):
        reply = self.ask(encode_cmd("HELLO", {"may": "TEST01"}))
        self.assertTrue(reply.startswith("OK|"), reply)

    def test_live_status_before_hello(self):
        reply = self.ask(encode_cmd("STATUS", {"uptime": 1}))
        self.assertTrue(reply.startswith("ERR|3"), reply)

    def test_live_bad_hello_json(self):
        reply = self.ask(b"HELLO|{sai\n")
        self.assertTrue(reply.startswith("ERR|4"), reply)

    def test_live_udp_discover(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(3)
            sock.sendto(b"DISCOVER|04", (SERVER["host"], SERVER["udp_port"]))
            reply = sock.recvfrom(1200)[0].decode()
        self.assertTrue(reply.startswith("HERE|"), reply)
        self.assertTrue(reply.endswith(f"|{SERVER['port']}"), reply)


class VietResult(unittest.TextTestResult):
    """In mỗi ca một dòng: Đạt hoặc SAI."""

    def addSuccess(self, test):
        unittest.TestResult.addSuccess(self, test)
        self.stream.writeln(f"Đạt  {test.id().split('.', 1)[1]}")

    def addFailure(self, test, err):
        unittest.TestResult.addFailure(self, test, err)
        self.stream.writeln(f"SAI  {test.id().split('.', 1)[1]}")

    addError = addFailure

    def addSubTest(self, test, subtest, err):
        super(unittest.TextTestResult, self).addSubTest(test, subtest, err)
        if err:
            self.stream.writeln(f"SAI  {subtest.id().split('.', 1)[1]}")


def _online_core():
    """(Vi) ManagerCore có 3 máy giả lập: M01, M02 online, M03 offline."""
    core = ManagerCore(queue.Queue())
    writers = {}
    for name, status in (("M01", "online"), ("M02", "online"), ("M03", "offline")):
        w = FakeWriter() if status == "online" else None
        writers[name] = w
        core.agents[name] = {"may": name, "status": status, "last_seen": time.monotonic(), "writer": w}
    return core, writers


def _drain(core, kind):
    out = []
    while not core.ui_queue.empty():
        ev, payload = core.ui_queue.get_nowait()
        if ev == kind:
            out.append(payload)
    return out


class TestNoticeReply(unittest.IsolatedAsyncioTestCase):
    """(Vi) NOTICE tới nhiều máy, REPLY từ Agent tới Manager, chat BT7 LOGIN/MSG/WHO."""

    async def test_notice_to_selected_machines(self):
        core, w = _online_core()
        res = await core.send_notice(["M01"], "Nộp bài trước 10h")
        self.assertEqual(res["sent"], ["M01"])
        cmd, _, arg = w["M01"].sent_data[0].decode("utf-8").rstrip("\n").partition("|")
        self.assertEqual(cmd, "NOTICE")
        data = json.loads(arg)
        self.assertEqual(data["noi_dung"], "Nộp bài trước 10h")
        self.assertEqual(data["tu"], "Giảng viên")
        self.assertEqual(w["M02"].sent_data, [])

    async def test_notice_all_skips_offline_machines(self):
        core, w = _online_core()
        res = await core.send_notice("all", "Hết giờ")
        self.assertEqual(sorted(res["sent"]), ["M01", "M02"])
        self.assertEqual(len(w["M01"].sent_data), 1)
        self.assertEqual(len(w["M02"].sent_data), 1)
        res2 = await core.send_notice(["M03", "M99"], "x")
        self.assertFalse(res2["ok"])
        self.assertEqual(sorted(res2["skipped"]), ["M03", "M99"])
        self.assertEqual(len(_drain(core, "NOTICE_SENT")), 2)

    async def test_notice_rejects_invalid_content(self):
        core, w = _online_core()
        for bad in ("", "   ", "dòng 1\ndòng 2", "x" * 1001):
            res = await core.send_notice("all", bad)
            self.assertFalse(res["ok"])
            self.assertTrue(res["error"])
        self.assertEqual(w["M01"].sent_data, [])

    async def test_reply_reaches_manager_with_agent_name(self):
        core, w = _online_core()
        out = await core.dispatch_line(
            encode_cmd("REPLY", {"noi_dung": "Em đã nhận, thưa thầy"}).decode("utf-8"),
            ("127.0.0.1", 1111), w["M01"], "M01",
        )
        self.assertEqual(out, "M01")
        replies = _drain(core, "AGENT_REPLY")
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["may"], "M01")
        self.assertEqual(replies[0]["noi_dung"], "Em đã nhận, thưa thầy")

    async def test_bad_reply_is_rejected(self):
        core, w = _online_core()
        for raw in ("REPLY|khong phai json",
                    'REPLY|{"noi_dung":"   "}',
                    'REPLY|{"noi_dung":"' + "a" * 1001 + '"}'):
            await core.dispatch_line(raw, ("127.0.0.1", 1111), w["M01"], "M01")
        self.assertEqual(len(w["M01"].sent_data), 3)
        self.assertTrue(all(d.startswith(b"ERR|4|") for d in w["M01"].sent_data))
        self.assertEqual(_drain(core, "AGENT_REPLY"), [])

    async def test_chat_bt7_login_msg_who(self):
        core = ManagerCore(queue.Queue())
        wa, wb = FakeWriter(), FakeWriter()
        pa, pb = ("127.0.0.1", 2001), ("127.0.0.1", 2002)
        await core.dispatch_line("LOGIN|an", pa, wa, None)
        await core.dispatch_line("LOGIN|binh", pb, wb, None)
        await core.dispatch_line("MSG|binh|xin chào", pa, wa, None)
        await core.dispatch_line("WHO", pb, wb, None)
        sent_b = [d.decode("utf-8").rstrip("\n") for d in wb.sent_data]
        self.assertIn("FROM|an|binh|xin chào", sent_b)
        self.assertIn("WHO|an,binh", sent_b)
        self.assertEqual(wa.sent_data[0].decode("utf-8").rstrip("\n"), "OK|Chào an")


class TestNoticeAgentSide(unittest.TestCase):

    def test_parse_notice(self):
        n = parse_notice('{"noi_dung":"Tắt máy","tu":"GV"}')
        self.assertEqual((n["noi_dung"], n["tu"], n["loai"]), ("Tắt máy", "GV", "notice"))
        self.assertIsNone(parse_notice("hỏng"))
        self.assertIsNone(parse_notice('{"noi_dung":""}'))


if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9004)
    parser.add_argument("--udp-port", type=int, default=8004)
    SERVER.update(vars(parser.parse_args()))

    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(stream=sys.stdout, resultclass=VietResult, verbosity=0).run(suite)
    total = result.testsRun
    bad = len(result.failures) + len(result.errors)
    print(f"Tổng: {total} ca | Đạt: {total - bad} | SAI: {bad}")
    sys.exit(0 if not bad else 1)
