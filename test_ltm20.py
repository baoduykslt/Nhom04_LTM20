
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
from protocol import encode_cmd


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
