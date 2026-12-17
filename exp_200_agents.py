# exp_200_agents.py
# Thành viên 5 - Trần Thị Mỹ Hậu: thí nghiệm 200 tác tử.
#   python exp_200_agents.py                 (mặc định 200 tác tử, ngắt 20 + treo 20)
# Script tự mở máy quản lý ở TIẾN TRÌNH RIÊNG (dùng ManagerCore của manager_server.py)
# để số RAM đo được không lẫn với bộ nhớ của 200 tác tử giả lập.

import argparse
import asyncio
import json
import logging
import os
import queue
import sys
import time

from manager_server import ManagerCore
from protocol import encode_cmd, parse_cmd, parse_json_arg

STATUS_INTERVAL = 5.0


def rss_mb() -> float:
    """RAM đang dùng (MB) của tiến trình hiện tại, chỉ dùng thư viện chuẩn."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                    "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        get = ctypes.windll.psapi.GetProcessMemoryInfo
        get.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        c = Counters()
        c.cb = ctypes.sizeof(c)
        get(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.WorkingSetSize / 1024 ** 2
    if os.path.exists("/proc/self/status"):
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS"):
                    return int(line.split()[1]) / 1024
    import resource  # macOS: giá trị đỉnh, đơn vị byte
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2


# ---------------- Tiến trình máy quản lý ----------------

class TimedQueue(queue.Queue):
    """Thay hàng đợi UI: ghi lại thời điểm máy quản lý phát hiện offline / nhận RESULT."""

    def __init__(self):
        super().__init__()
        self.offline: dict[str, float] = {}
        self.results: set[str] = set()

    def put(self, item, *args, **kwargs):
        event, payload = item
        if event == "AGENT_UPDATE" and payload.get("status") == "offline":
            self.offline.setdefault(payload["may"], time.time())
        elif event == "CMD_RESULT":
            self.results.add(payload["may"])


async def run_all(core: ManagerCore, events: TimedQueue) -> dict:
    """Gửi RUN tới mọi máy đang chạy và đợi gom đủ RESULT."""
    targets = [n for n, a in core.agents.items() if a["status"] == "online"]
    events.results.clear()
    start = time.perf_counter()
    if hasattr(core, "run_command_on_agents"):  # hàm của Hưng (khi đã ghép)
        await core.run_command_on_agents(targets, "hostname", 10)
        how = "run_command_on_agents"
    else:
        how = "gửi RUN trực tiếp (chưa có hàm của Hưng)"
        await asyncio.gather(*(core.send_safe(
            core.agents[n]["writer"],
            encode_cmd("RUN", {"ma_lenh": "hostname", "ma_yc": f"exp-{n}", "timeout": 10}))
            for n in targets))
    while len(events.results) < len(targets) and time.perf_counter() - start < 15:
        await asyncio.sleep(0.002)
    return {"sent": len(targets), "got": len(events.results),
            "ms": (time.perf_counter() - start) * 1000, "how": how}


async def server_child():
    logging.disable(logging.CRITICAL)
    events = TimedQueue()
    core = ManagerCore(ui_queue=events, max_clients=1000)
    server = await asyncio.start_server(core.handle_client, "127.0.0.1", 0, backlog=512)
    reaper = asyncio.create_task(core.reap_heartbeat_loop())

    def say(obj):
        print(json.dumps(obj), flush=True)

    say({"port": server.sockets[0].getsockname()[1], "rss": rss_mb()})
    while True:
        cmd = (await asyncio.to_thread(sys.stdin.readline)).strip()
        if cmd == "stats":
            say({"rss": rss_mb(),
                 "online": sum(a["status"] == "online" for a in core.agents.values())})
        elif cmd == "run":
            say(await run_all(core, events))
        elif cmd == "offline":
            say(events.offline)
        else:
            break
    reaper.cancel()
    server.close()


# ---------------- Tiến trình 200 tác tử ----------------

class FakeAgent:
    def __init__(self, name: str):
        self.name = name
        self.silent = False
        self.last_status = 0.0
        self.tasks = []

    async def start(self, port: int):
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", port)
        self.writer.write(encode_cmd("HELLO", {"may": self.name, "user": "exp"}))
        await self.writer.drain()
        reply = await asyncio.wait_for(self.reader.readline(), 10)
        assert reply.startswith(b"OK|"), reply
        self.tasks = [asyncio.create_task(self.heartbeat()),
                      asyncio.create_task(self.listen())]

    async def heartbeat(self):
        while True:
            if not self.silent:
                self.writer.write(encode_cmd("STATUS", {"uptime": 1, "dia_trong": 1.0}))
                self.last_status = time.time()
                await self.writer.drain()
            await asyncio.sleep(STATUS_INTERVAL)

    async def listen(self):
        while raw := await self.reader.readline():
            cmd, arg = parse_cmd(raw.decode("utf-8", errors="replace"))
            if cmd == "RUN" and not self.silent:
                # Agent giả lập: trả RESULT ngay, không chạy lệnh thật
                req = parse_json_arg(arg)
                self.writer.write(encode_cmd("RESULT", {
                    "ma_yc": req["ma_yc"], "ma_thoat": 0, "dau_ra": self.name}))
                await self.writer.drain()

    def kill(self):
        for t in self.tasks:
            t.cancel()
        self.writer.transport.abort()


async def experiment(count: int, group: int):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, os.path.abspath(__file__), "--server-child",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

    async def read():
        return json.loads(await asyncio.wait_for(proc.stdout.readline(), 40))

    async def ask(cmd: str):
        proc.stdin.write((cmd + "\n").encode())
        await proc.stdin.drain()
        return await read()

    hello = await read()
    agents = [FakeAgent(f"E{i:03d}") for i in range(count)]
    limit = asyncio.Semaphore(50)

    async def connect(agent):
        async with limit:
            await agent.start(hello["port"])

    t0 = time.perf_counter()
    await asyncio.gather(*(connect(a) for a in agents))
    connect_s = time.perf_counter() - t0

    print("Đang giữ kết nối và gửi STATUS trong 12 giây...")
    samples = []
    for _ in range(4):
        await asyncio.sleep(3)
        samples.append(await ask("stats"))

    runs = []
    for _ in range(5):
        runs.append(await ask("run"))

    # Nhóm 1: đóng đột ngột (tiến trình chết). Nhóm 2: im lặng (rút dây mạng)
    print("Ngắt đột ngột hai nhóm tác tử, chờ tối đa 20 giây...")
    crashed, frozen = agents[:group], agents[group:2 * group]
    killed_at = {a.name: time.time() for a in crashed}
    for a in crashed:
        a.kill()
    for a in frozen:
        a.silent = True
    frozen_at = time.time()
    await asyncio.sleep(20)
    offline = await ask("offline")

    def summary(values):
        if not values:
            return "không phát hiện được"
        return (f"nhỏ nhất {min(values):.3f}s | TB {sum(values) / len(values):.3f}s"
                f" | lớn nhất {max(values):.3f}s ({len(values)}/{group} máy)")

    rss = [s["rss"] for s in samples]
    ms = sorted(r["ms"] for r in runs)
    print(f"\n===== KẾT QUẢ ({count} tác tử, {sys.platform}, Python {sys.version.split()[0]}) =====")
    print(f"Thời gian kết nối + HELLO đủ {count} máy: {connect_s:.3f}s")
    print(f"(1) RAM máy quản lý: chưa có kết nối {hello['rss']:.1f} MB | "
          f"{samples[-1]['online']} máy online: TB {sum(rss) / len(rss):.1f} MB, đỉnh {max(rss):.1f} MB"
          f" | tăng {(max(rss) - hello['rss']) * 1024 / count:.1f} KB/máy")
    print("(2) Độ trễ phát hiện máy chết:")
    print("    Đóng kết nối đột ngột :",
          summary([offline[n] - t for n, t in killed_at.items() if n in offline]))
    print("    Treo, tính từ lúc treo:",
          summary([offline[a.name] - frozen_at for a in frozen if a.name in offline]))
    print("    Treo, tính từ STATUS cuối:",
          summary([offline[a.name] - a.last_status for a in frozen if a.name in offline]))
    print(f"(3) RUN -> gom RESULT, 5 lần: trung vị {ms[2]:.1f} ms, lớn nhất {ms[-1]:.1f} ms,"
          f" nhận ít nhất {min(r['got'] for r in runs)}/{runs[0]['sent']} ({runs[0]['how']})")

    for a in agents:
        a.kill()
    proc.stdin.write(b"quit\n")
    await proc.wait()


if __name__ == "__main__":
    for stream in (sys.stdout,):
        stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Thí nghiệm 200 tác tử")
    p.add_argument("--agents", type=int, default=200)
    p.add_argument("--group", type=int, default=20, help="Số máy mỗi nhóm bị ngắt")
    p.add_argument("--server-child", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    asyncio.run(server_child() if args.server_child
                else experiment(args.agents, args.group))
