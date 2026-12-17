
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
from agent_app import parse_notice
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
    unittest.main(verbosity=2)
