# demo/run_demo.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Tiện ích khởi chạy nhanh trên 1 máy: mở 1 Manager (GUI) + nhiều Agent (M01 có GUI, còn lại headless).
#
# Lệnh chạy:
#   python demo/run_demo.py
#   python demo/run_demo.py --agents 5 --gui-agents 2

import argparse
import os
import subprocess
import sys
import time

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def main():
    parser = argparse.ArgumentParser(description="Khởi chạy nhanh demo LTM20 trên 1 máy")
    parser.add_argument("--port", type=int, default=9004)
    parser.add_argument("--agents", type=int, default=4, help="Tổng số tác tử giả lập (M01..)")
    parser.add_argument("--gui-agents", type=int, default=1, help="Số tác tử đầu tiên mở cửa sổ GUI")
    args = parser.parse_args()

    procs: list[subprocess.Popen] = []
    try:
        print(f"[DEMO] Đang khởi động Manager Server trên cổng {args.port}...")
        mgr = subprocess.Popen(
            [sys.executable, "manager_server.py", "--host", "0.0.0.0", "--port", str(args.port)],
            cwd=ROOT_DIR,
        )
        procs.append(mgr)
        time.sleep(1.5)

        for i in range(1, args.agents + 1):
            name = f"M{i:02d}"
            cmd = [
                sys.executable,
                "agent_app.py",
                "--host", "127.0.0.1",
                "--port", str(args.port),
                "--name", name,
            ]
            if i > args.gui_agents:
                cmd.append("--headless")
            print(f"[DEMO] Khởi động tác tử {name} ({'GUI' if i <= args.gui_agents else 'headless'})...")
            procs.append(subprocess.Popen(cmd, cwd=ROOT_DIR))
            time.sleep(0.15)

        print("[DEMO] Hệ thống đã sẵn sàng. Đóng cửa sổ Manager hoặc nhấn Ctrl+C để dừng tất cả.")
        mgr.wait()
    except KeyboardInterrupt:
        print("\n[DEMO] Đang dừng toàn bộ tiến trình...")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            if p.poll() is None:
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
        print("[DEMO] Đã dọn sạch toàn bộ tiến trình.")


if __name__ == "__main__":
    main()
