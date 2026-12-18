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
import hashlib
import hmac
import logging
import os
import platform
import queue
import shutil
import socket
import sys
import threading
import time

from agent_file import handle_file
from protocol import (
    MAX_DGRAM,
    MAX_LINE,
    MAX_NAME,
    encode_cmd,
    parse_cmd,
    parse_json_arg,
    split_lines,
    validate_text,
)
from remote_cmd import start_run_thread

DEFAULT_TCP_PORT = 9004
DEFAULT_UDP_PORT = 8004
STATUS_INTERVAL = 5.0

# (Vi) Trạng thái dùng chung giữa luồng mạng và cửa sổ tkinter của Tác tử
STOP_EVENT = threading.Event()
UI_EVENTS: queue.Queue = queue.Queue()      # luồng mạng -> giao diện (Queue + root.after)
CONN = {"sock": None, "lock": None}         # kết nối hiện tại, dùng để gửi REPLY / QUIT
HEADLESS = False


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


def parse_notice(arg: str):
    """(Vi) Phân tích NOTICE|{noi_dung, tu, loai}. Trả về dict hợp lệ hoặc None."""
    try:
        data = parse_json_arg(arg)
    except Exception:
        return None
    text = data.get("noi_dung")
    if not isinstance(text, str) or not text.strip():
        return None
    tu, loai = data.get("tu"), data.get("loai")
    return {
        "noi_dung": text,
        "tu": tu[:MAX_NAME] if isinstance(tu, str) and tu else "Giảng viên",
        "loai": loai if loai in ("notice", "chat") else "notice",
    }


def send_reply(noi_dung: str) -> str | None:
    """(Vi) Gửi REPLY|{noi_dung} lên Manager. Trả về chuỗi lỗi, hoặc None nếu gửi được."""
    noi_dung = (noi_dung or "").strip()
    err = validate_text(noi_dung)
    if err:
        return err
    sock, lock = CONN["sock"], CONN["lock"]
    if sock is None or lock is None:
        return "Chưa kết nối tới máy quản lý"
    try:
        with lock:
            sock.sendall(encode_cmd("REPLY", {"noi_dung": noi_dung}))
    except OSError as exc:
        return f"Gửi thất bại: {exc}"
    return None


def close_connection():
    """(Vi) Thoát gọn: gửi QUIT (nếu được) rồi đóng kết nối."""
    sock, lock = CONN["sock"], CONN["lock"]
    if sock is None:
        return
    try:
        if lock:
            with lock:
                sock.sendall(b"QUIT\n")
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
    CONN["sock"] = None


def hash_exit_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    """Băm mật khẩu thoát Agent bằng PBKDF2-HMAC-SHA256 có muối (Mục 3 - Bảo mật cơ bản)."""
    if salt is None:
        salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return salt, digest


def verify_exit_password(attempt: str, salt: bytes, expected_hash: bytes) -> bool:
    """Kiểm tra mật khẩu nhập vào với mã băm đã lưu."""
    if not isinstance(attempt, str):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", attempt.encode("utf-8"), salt, 100_000)
    return hmac.compare_digest(digest, expected_hash)


def run_agent_gui(agent_name: str, exit_pass: str = "nhom04"):
    """(Vi) Cửa sổ tkinter của Tác tử: hiện NOTICE, có ô nhập + nút Trả lời (REPLY).
    Chạy ở luồng chính; luồng mạng đẩy sự kiện vào UI_EVENTS, giao diện lấy ra bằng root.after()."""
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    exit_salt, exit_hash = hash_exit_password(exit_pass)
    focus_win_ref = {"win": None}

    root = tk.Tk()
    root.title(f"Tác tử {agent_name} - Nhóm 04")
    root.geometry("480x360")

    ttk.Label(
        root,
        text=f"Máy {agent_name} - Tin nhắn từ giảng viên",
        font=("Arial", 11, "bold"),
    ).pack(pady=(8, 2))

    status_lbl = tk.Label(
        root,
        text="Đang kết nối tới máy quản lý...",
        bg="#FFF3CD",
        fg="#856404",
        font=("Arial", 9, "bold"),
        pady=4,
    )
    status_lbl.pack(fill="x", padx=8, pady=(0, 4))

    log = tk.Text(root, state="disabled", height=12, wrap="word", font=("Arial", 10))
    log.tag_configure("in", foreground="#0b5394")
    log.tag_configure("out", foreground="#38761d")
    log.tag_configure("sys", foreground="#b45309")
    log.pack(fill="both", expand=True, padx=8, pady=4)

    def add(text: str, tag: str):
        log.configure(state="normal")
        log.insert("end", f"[{time.strftime('%H:%M:%S')}] {text}\n", tag)
        log.see("end")
        log.configure(state="disabled")

    def do_reply(entry: ttk.Entry) -> bool:
        text = entry.get().strip()
        err = send_reply(text)
        if err:
            messagebox.showwarning("Không gửi được", err)
            return False
        add(f"Bạn: {text}", "out")
        entry.delete(0, "end")
        return True

    bar = ttk.Frame(root)
    bar.pack(fill="x", padx=8, pady=(0, 8))
    entry = ttk.Entry(bar)
    entry.pack(side="left", fill="x", expand=True)
    entry.bind("<Return>", lambda _e: do_reply(entry))
    ttk.Button(bar, text="Trả lời (REPLY)", command=lambda: do_reply(entry)).pack(side="left", padx=(6, 0))

    def popup(notice: dict):
        win = tk.Toplevel(root)
        win.title("THÔNG BÁO TỪ GIẢNG VIÊN")
        win.geometry("440x210")
        win.attributes("-topmost", True)
        banner = tk.Label(
            win,
            text=f"THÔNG BÁO TỪ {notice['tu'].upper()}",
            bg="#FFF3CD",
            fg="#856404",
            font=("Arial", 10, "bold"),
            pady=6,
        )
        banner.pack(fill="x")
        ttk.Label(
            win,
            text=notice["noi_dung"],
            wraplength=410,
            font=("Arial", 12, "bold"),
        ).pack(anchor="w", padx=14, pady=(14, 10))
        ttk.Button(win, text="Đã đọc", command=win.destroy).pack(pady=(6, 12))
        win.bell()

    def show_focus_lock(msg: str):
        if focus_win_ref["win"] is not None:
            return
        fwin = tk.Toplevel(root)
        fwin.title("Tập trung lên bảng")
        fwin.configure(bg="#1B365D")
        fwin.attributes("-fullscreen", True)
        fwin.attributes("-topmost", True)
        fwin.protocol("WM_DELETE_WINDOW", lambda: None)
        fwin.bind("<Alt-F4>", lambda _e: "break")
        fwin.bind("<Escape>", lambda _e: "break")
        tk.Label(
            fwin,
            text=msg or "VUI LÒNG TẬP TRUNG LÊN BẢNG",
            bg="#1B365D",
            fg="#FFFFFF",
            font=("Arial", 28, "bold"),
            wraplength=900,
        ).pack(expand=True)
        tk.Label(
            fwin,
            text="(Màn hình sẽ tự mở khóa khi giảng viên kết thúc chế độ tập trung)",
            bg="#1B365D",
            fg="#CBD5E1",
            font=("Arial", 12),
        ).pack(pady=(0, 40))
        focus_win_ref["win"] = fwin

    def close_focus_lock():
        fwin = focus_win_ref["win"]
        if fwin is not None:
            try:
                fwin.destroy()
            except Exception:
                pass
            focus_win_ref["win"] = None

    def poll():
        try:
            while True:
                kind, data = UI_EVENTS.get_nowait()
                if kind == "NOTICE":
                    if data["loai"] == "notice":
                        add(f"[THÔNG BÁO] {data['tu']}: {data['noi_dung']}", "sys")
                        popup(data)
                    else:
                        add(f"{data['tu']}: {data['noi_dung']}", "in")
                        root.bell()
                elif kind == "FOCUS_LOCK":
                    add("*** Giảng viên đã bật chế độ Tập trung lên bảng.", "sys")
                    show_focus_lock(data)
                elif kind == "FOCUS_UNLOCK":
                    add("*** Giảng viên đã mở khóa màn hình.", "sys")
                    close_focus_lock()
                elif kind == "CONN_STATE":
                    if data.get("connected"):
                        status_lbl.configure(text=data.get("text", "Đã kết nối"), bg="#D4EDDA", fg="#155724")
                    else:
                        close_focus_lock()
                        status_lbl.configure(text=data.get("text", "Mất kết nối"), bg="#F8D7DA", fg="#721C24")
                elif kind == "SYS":
                    add(f"*** {data}", "sys")
        except queue.Empty:
            pass
        root.after(100, poll)

    def on_close():
        if exit_pass:
            pwd = simpledialog.askstring(
                "Xác nhận thoát Tác tử",
                "Nhập mật khẩu quản trị để thoát Tác tử:",
                show="*",
                parent=root,
            )
            if pwd is None:
                return
            if not verify_exit_password(pwd, exit_salt, exit_hash):
                messagebox.showerror("Sai mật khẩu", "Mật khẩu không đúng, không thể thoát tác tử!", parent=root)
                return
        close_focus_lock()
        STOP_EVENT.set()
        close_connection()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(100, poll)
    root.mainloop()


def handle_server_command(line: str, sock: socket.socket, send_lock: threading.Lock,
                          buf: bytearray | None = None):
    """Điều phối lệnh nhận từ máy quản lý sang module của từng thành viên."""
    cmd, arg = parse_cmd(line)
    if cmd in ("OK", "PONG"):
        return
    if cmd == "ERR":
        logging.warning("Server báo lỗi: %s", line)
        return
    if cmd == "SYS":
        logging.info("[SYS] %s", arg)
        if not HEADLESS:
            UI_EVENTS.put(("SYS", arg))
        return
    if cmd == "NOTICE":
        notice = parse_notice(arg)
        if notice is None:
            logging.warning("NOTICE sai định dạng: %s", arg)
            return
        logging.info("[NOTICE từ %s] %s", notice["tu"], notice["noi_dung"])
        if not HEADLESS:
            UI_EVENTS.put(("NOTICE", notice))
        return
    if cmd == "RUN":
        # Hưng: kiểm tra whitelist, chạy subprocess.run(shell=False) ở luồng riêng, gửi RESULT/ERR
        start_run_thread(arg, sock, send_lock)
        return
    if cmd == "FILE":
        handle_file(arg, sock, buf, send_lock)
        return
    if cmd == "FOCUS_LOCK":
        msg = "VUI LÒNG TẬP TRUNG LÊN BẢNG"
        try:
            msg = parse_json_arg(arg).get("noi_dung", msg)
        except Exception:
            pass
        if not HEADLESS:
            UI_EVENTS.put(("FOCUS_LOCK", msg))
        return
    if cmd == "FOCUS_UNLOCK":
        if not HEADLESS:
            UI_EVENTS.put(("FOCUS_UNLOCK", ""))
        return
    logging.debug("Thông điệp chưa xử lý: %s", line)


def run_agent_loop(args):
    start_ts = time.monotonic()
    backoff = 1
    stop_event = STOP_EVENT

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
            CONN["sock"], CONN["lock"] = sock, send_lock
            with send_lock:
                sock.sendall(encode_cmd("HELLO", collect_hello_info(args.name)))
            if not HEADLESS:
                UI_EVENTS.put(("CONN_STATE", {"connected": True, "text": f"Đã kết nối tới máy quản lý ({host}:{port})"}))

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
            CONN["sock"] = None
            CONN["lock"] = None
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

        if not stop_event.is_set():
            if not HEADLESS:
                UI_EVENTS.put(("CONN_STATE", {"connected": False, "text": f"Đã đóng kết nối - thử kết nối lại sau {backoff}s..."}))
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
    parser.add_argument("--exit-pass", default="nhom04", help="Mật khẩu quản trị để thoát cửa sổ Agent")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(threadName)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    global HEADLESS
    HEADLESS = args.headless
    if args.selftest:
        sys.exit(run_selftest(args))
    try:
        if args.headless:
            run_agent_loop(args)
        else:
            # Mạng chạy ở luồng phụ, tkinter ở luồng chính
            threading.Thread(target=run_agent_loop, args=(args,), name="AgentNet", daemon=True).start()
            run_agent_gui(args.name, exit_pass=args.exit_pass)
    except KeyboardInterrupt:
        STOP_EVENT.set()
        close_connection()
        logging.info("Dừng Agent %s.", args.name)


if __name__ == "__main__":
    main()