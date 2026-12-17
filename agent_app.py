# agent_app.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Khung Tác tử (Agent) chạy trên máy sinh viên:
#   - Tự tìm server qua UDP broadcast (--find) hoặc kết nối trực tiếp (--host)
#   - Gửi HELLO khi vào và nhịp tim STATUS mỗi 5 giây
#   - Tự kết nối lại theo exponential backoff (1, 2, 4... tối đa 30s) khi mất kết nối
#   - Hỗ trợ --headless để chạy nhiều tác tử giả lập trên 1 máy
#
# Lệnh chạy:
#   python agent_app.py --host 127.0.0.1 --port 9004 --name M01 --headless
#   python agent_app.py --find --port 9004 --name M01 --headless

import argparse
import getpass
import logging
import os
import platform
import shutil
import socket
import sys
import threading
import time

from agent_file import handle_file
from protocol import MAX_DGRAM, MAX_LINE, encode_cmd, parse_cmd, parse_json_arg, split_lines
from remote_cmd import start_run_thread

DEFAULT_TCP_PORT = 9004
DEFAULT_UDP_PORT = 8004
STATUS_INTERVAL = 5.0


def get_local_ip() -> str:
    """Lấy IP LAN thực của máy bằng socket UDP không gửi gói tin; fallback về 127.0.0.1."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


def discover_server(udp_port: int, broadcast_addr: str = "255.255.255.255", timeout: float = 2.0) -> tuple[str, int] | None:
    """Tìm máy quản lý trong LAN bằng UDP broadcast DISCOVER -> HERE."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(timeout)
    try:
        sock.sendto(b"DISCOVER|04", (broadcast_addr, udp_port))
        data, addr = sock.recvfrom(MAX_DGRAM)
        text = data.decode("utf-8", errors="replace").strip()
        parts = text.split("|")
        if len(parts) == 3 and parts[0] == "HERE":
            return addr[0], int(parts[2])
    except (TimeoutError, OSError):
        return None
    finally:
        sock.close()
    return None


def collect_hello_info(agent_name: str) -> dict:
    """Thu thập thông tin máy ban đầu cho gói HELLO."""
    disk = shutil.disk_usage(os.getcwd())
    return {
        "may": agent_name,
        "user": getpass.getuser(),
        "ip": get_local_ip(),
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "dia_trong": round(disk.free / (1024 ** 3), 2),
    }


def collect_status_info(start_ts: float) -> dict:
    """Thu thập thông số nhịp tim STATUS mỗi 5 giây."""
    disk = shutil.disk_usage(os.getcwd())
    return {
        "uptime": int(time.monotonic() - start_ts),
        "dia_trong": round(disk.free / (1024 ** 3), 2),
    }


def handle_server_command(line: str, sock: socket.socket, send_lock: threading.Lock,
                          buf: bytearray):
    """Điều phối lệnh nhận từ máy quản lý sang module của từng thành viên."""
    cmd, arg = parse_cmd(line)
    if cmd in ("OK", "PONG"):
        return
    if cmd == "ERR":
        logging.warning("Server báo lỗi: %s", line)
        return
    if cmd == "NOTICE":
        # TODO (Vi): Hiện hộp thoại thông báo + nút REPLY gửi lại Server
        logging.info("[NOTICE] %s", arg)
        return
    if cmd == "RUN":
        # Hưng: kiểm tra whitelist, chạy subprocess.run(shell=False) ở luồng riêng, gửi RESULT/ERR
        start_run_thread(arg, sock, send_lock)
        return
    if cmd == "FILE":
        handle_file(arg, sock, buf, send_lock)
        return
    logging.debug("Thông điệp chưa xử lý: %s", line)


def run_agent_loop(args):
    start_ts = time.monotonic()
    backoff = 1
    stop_event = threading.Event()

    while not stop_event.is_set():
        host, port = args.host, args.port
        if args.find:
            found = discover_server(args.udp_port, broadcast_addr=args.broadcast)
            if found:
                host, port = found
                logging.info("Tìm thấy server qua UDP tại %s:%d", host, port)
            else:
                logging.warning("Không thấy phản hồi UDP, thử kết nối dự phòng %s:%d", host, port)

        sock = None
        try:
            sock = socket.create_connection((host, port), timeout=10.0)
            sock.settimeout(None)
            logging.info("Đã kết nối TCP tới %s:%d", host, port)
            backoff = 1  # Reset backoff khi kết nối thành công

            send_lock = threading.Lock()
            with send_lock:
                sock.sendall(encode_cmd("HELLO", collect_hello_info(args.name)))

            conn_closed = threading.Event()

            def heartbeat_worker():
                while not conn_closed.is_set() and not stop_event.is_set():
                    if conn_closed.wait(STATUS_INTERVAL):
                        break
                    try:
                        with send_lock:
                            sock.sendall(encode_cmd("STATUS", collect_status_info(start_ts)))
                    except OSError:
                        conn_closed.set()
                        break

            hb_thread = threading.Thread(target=heartbeat_worker, name="HeartbeatThread", daemon=True)
            hb_thread.start()

            # (Hậu - FILE) Tách TỪNG dòng một: sau dòng FILE là dữ liệu nhị phân,
            # nếu tách cả bộ đệm thì các byte b"\n" trong tệp sẽ bị hiểu là dòng lệnh.
            buf = bytearray()
            while not stop_event.is_set():
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while (end := buf.find(b"\n")) >= 0:
                    line = bytes(buf[:end]).decode("utf-8", errors="replace").rstrip("\r")
                    del buf[:end + 1]
                    if line.strip():
                        handle_server_command(line, sock, send_lock, buf)
                if len(buf) > MAX_LINE:
                    raise ConnectionError("Dòng từ server vượt quá giới hạn")

            conn_closed.set()
        except (ConnectionRefusedError, ConnectionResetError, TimeoutError, OSError) as exc:
            logging.warning("Mất kết nối (%s). Thử lại sau %ds...", exc, backoff)
        except KeyboardInterrupt:
            stop_event.set()
            break
        finally:
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

        if not stop_event.is_set():
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


def run_selftest(args) -> int:
    """Tự kiểm tra kết nối mạng không cần màn hình (--selftest)."""
    host, port = args.host, args.port
    if args.find:
        found = discover_server(args.udp_port, broadcast_addr=args.broadcast)
        if not found:
            logging.error("[SELFTEST] Không tìm thấy server qua UDP broadcast.")
            return 1
        host, port = found

    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=5.0)
        sock.settimeout(5.0)
        buf = b""

        def read_next_line() -> str:
            nonlocal buf
            while True:
                lines, buf = split_lines(buf, strict=False)
                if lines:
                    return lines[0]
                chunk = sock.recv(4096)
                if not chunk:
                    raise EOFError("Server đóng kết nối sớm")
                buf += chunk

        sock.sendall(encode_cmd("HELLO", collect_hello_info(args.name)))
        resp1 = read_next_line()
        if not resp1.startswith("OK|"):
            logging.error("[SELFTEST] HELLO thất bại: %s", resp1)
            return 1

        sock.sendall(encode_cmd("STATUS", collect_status_info(time.monotonic())))
        sock.sendall(b"PING|selftest\n")
        resp2 = read_next_line()
        if resp2 != "PONG|selftest":
            logging.error("[SELFTEST] PING/PONG thất bại: %s", resp2)
            return 1

        logging.info("[SELFTEST] Đạt: HELLO + STATUS + PING/PONG tại %s:%d", host, port)
        return 0
    except (ConnectionRefusedError, ConnectionResetError, TimeoutError, EOFError, OSError) as exc:
        logging.error("[SELFTEST] Lỗi kết nối: %s", exc)
        return 1
    finally:
        if sock:
            try:
                sock.close()
            except OSError:
                pass


def main():
    parser = argparse.ArgumentParser(description="LTM20 Agent - Nhóm 04")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_TCP_PORT)
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT)
    parser.add_argument("--broadcast", default="255.255.255.255", help="Địa chỉ broadcast UDP")
    parser.add_argument("--name", default="M01", help="Mã máy (vd: M01, M02...)")
    parser.add_argument("--find", action="store_true", help="Tìm server bằng UDP broadcast")
    parser.add_argument("--headless", action="store_true", help="Chạy nền không bật GUI")
    parser.add_argument("--selftest", action="store_true", help="Chạy tự kiểm tra mạng rồi thoát")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(threadName)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    if args.selftest:
        sys.exit(run_selftest(args))

    try:
        run_agent_loop(args)
    except KeyboardInterrupt:
        logging.info("Dừng Agent %s.", args.name)


if __name__ == "__main__":
    main()