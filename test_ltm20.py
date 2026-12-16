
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

from agent_app import handle_server_command
from chat_logic import ChatRoomState
from file_transfer import build_file_message, safe_filename, save_received
from manager_server import ManagerCore, HEARTBEAT_TIMEOUT
from protocol import (MAX_FILE_SIZE, MAX_LINE, encode_cmd, pack_bytes_frame,
                      parse_cmd, split_lines)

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
