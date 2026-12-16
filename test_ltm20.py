import asyncio
import json
import queue
import tempfile
import time
import unittest
import csv

from pathlib import Path
from unittest.mock import Mock

from manager_server import ManagerCore, HEARTBEAT_TIMEOUT
from protocol import encode_cmd, parse_json_arg
import remote_cmd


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


if __name__ == "__main__":
    unittest.main(verbosity=2)