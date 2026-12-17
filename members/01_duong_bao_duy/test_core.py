# test_core.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Thành viên viết: Dương Bảo Duy
# Bộ kiểm thử phần lõi kết nối (UDP discovery, lỗi giao thức, dữ liệu hỏng, --selftest).
#
# Lệnh chạy (chạy khi manager_server.py đang mở):
#   python members/01_duong_bao_duy/test_core.py --host 127.0.0.1 --port 9004

import argparse
import os
import socket
import subprocess
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from protocol import MAX_DGRAM, MAX_LINE, encode_cmd, split_lines

PASS = 0
FAIL = 0


def report(cid: str, desc: str, ok: bool, detail: str = ""):
    global PASS, FAIL
    if ok:
        PASS += 1
        tag = "Đạt"
    else:
        FAIL += 1
        tag = "SAI"
    extra = f" [{detail}]" if detail else ""
    print(f"{cid:4s} | {desc:58s} -> {tag}{extra}")


def recv_line_timeout(sock: socket.socket, timeout: float = 5.0) -> str:
    sock.settimeout(timeout)
    buf = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            return ""
        buf += chunk
        lines, buf = split_lines(buf, strict=False)
        if lines:
            return lines[0]


def main():
    parser = argparse.ArgumentParser(description="Kiểm thử phần lõi kết nối - Dương Bảo Duy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9004)
    parser.add_argument("--udp-port", type=int, default=8004)
    args = parser.parse_args()

    # Ca 1: UDP DISCOVER -> HERE
    try:
        usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        usock.settimeout(3.0)
        usock.sendto(b"DISCOVER|04", (args.host, args.udp_port))
        data, _ = usock.recvfrom(MAX_DGRAM)
        resp = data.decode("utf-8", errors="replace").strip()
        ok = resp.startswith("HERE|") and resp.endswith(f"|{args.port}")
        report("c1", "UDP DISCOVER|04 nhận đúng HERE|<phòng>|<cổng>", ok, resp)
        usock.close()
    except Exception as exc:
        report("c1", "UDP DISCOVER|04 nhận đúng HERE|<phòng>|<cổng>", False, str(exc))

    # Ca 2: Gửi STATUS trước khi HELLO -> ERR|3
    try:
        with socket.create_connection((args.host, args.port), timeout=5.0) as s:
            s.sendall(encode_cmd("STATUS", {"uptime": 10, "dia_trong": 20.5}))
            resp = recv_line_timeout(s)
            report("c2", "Gửi STATUS trước khi HELLO trả ERR|3", resp.startswith("ERR|3|"), resp)
    except Exception as exc:
        report("c2", "Gửi STATUS trước khi HELLO trả ERR|3", False, str(exc))

    # Ca 3: STATUS có uptime âm -> ERR|2
    try:
        with socket.create_connection((args.host, args.port), timeout=5.0) as s:
            s.sendall(encode_cmd("HELLO", {"may": "TEST_DUY", "dia_trong": 10.0}))
            ok_hello = recv_line_timeout(s).startswith("OK|")
            s.sendall(encode_cmd("STATUS", {"uptime": -5, "dia_trong": 10.0}))
            resp = recv_line_timeout(s)
            report("c3", "STATUS có uptime âm bị từ chối với ERR|2", ok_hello and resp.startswith("ERR|2|"), resp)
    except Exception as exc:
        report("c3", "STATUS có uptime âm bị từ chối với ERR|2", False, str(exc))

    # Ca 4: Dữ liệu UTF-8 hỏng không làm chết server
    try:
        with socket.create_connection((args.host, args.port), timeout=5.0) as s:
            s.sendall(b"\xff\xfe\xfd\n")
            resp = recv_line_timeout(s)
        with socket.create_connection((args.host, args.port), timeout=5.0) as s2:
            s2.sendall(b"PING|alive\n")
            alive = recv_line_timeout(s2)
        report("c4", "Bytes UTF-8 hỏng không làm sập server", alive == "PONG|alive", f"err={resp}; alive={alive}")
    except Exception as exc:
        report("c4", "Bytes UTF-8 hỏng không làm sập server", False, str(exc))

    # Ca 5: Dòng vượt quá MAX_LINE (64 KB) bị chặn, server vẫn sống
    try:
        with socket.create_connection((args.host, args.port), timeout=5.0) as s:
            s.sendall(b"A" * (MAX_LINE + 100) + b"\n")
            resp = recv_line_timeout(s)
        with socket.create_connection((args.host, args.port), timeout=5.0) as s2:
            s2.sendall(b"PING|still_ok\n")
            alive = recv_line_timeout(s2)
        report("c5", "Dòng vượt quá 64 KB bị chặn, server vẫn phục vụ", alive == "PONG|still_ok", f"err={resp}; alive={alive}")
    except Exception as exc:
        report("c5", "Dòng vượt quá 64 KB bị chặn, server vẫn phục vụ", False, str(exc))

    # Ca 6: agent_app.py --selftest trả exit code 0
    try:
        res = subprocess.run(
            [sys.executable, os.path.join(ROOT_DIR, "agent_app.py"),
             "--host", args.host, "--port", str(args.port), "--name", "M_SELFTEST", "--selftest"],
            capture_output=True, text=True, timeout=10,
        )
        report("c6", "agent_app.py --selftest chạy thành công (exit=0)", res.returncode == 0, f"exit={res.returncode}")
    except Exception as exc:
        report("c6", "agent_app.py --selftest chạy thành công (exit=0)", False, str(exc))

    print(f"\nTổng kết test_core.py: {PASS} Đạt, {FAIL} SAI")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
