# remote_cmd.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Phần của Nguyễn Khánh Hưng: chạy lệnh từ xa an toàn phía Tác tử (RUN -> RESULT / ERR).
#
# Quy tắc an toàn:
#   - Chỉ chạy mã lệnh (ma_lenh) có trong whitelist.json; KHÔNG bao giờ chạy chuỗi lệnh thô.
#   - Luôn dùng subprocess.run(list, shell=False, timeout=...).
#   - Đầu ra (stdout + stderr) bị cắt tối đa 4 KB.
#
# Giao thức:
#   Server -> Agent : RUN|{"ma_lenh": "...", "ma_yc": "...", "timeout": 10}
#   Agent  -> Server: RESULT|{"ma_yc": "...", "ma_thoat": 0, "dau_ra": "..."}
#                     ERR|6|Mã lệnh không nằm trong danh sách trắng (ma_yc=...)
#                     ERR|7|Lệnh chạy quá thời gian cho phép (ma_yc=...)
#   (Phần "(ma_yc=...)" ở cuối dòng ERR để Server biết lỗi thuộc yêu cầu nào.)

import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading

from protocol import encode_cmd, encode_line, parse_json_arg

WHITELIST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "whitelist.json")

MAX_OUTPUT_BYTES = 4 * 1024   # 4 KB - trần đầu ra gửi về
DEFAULT_TIMEOUT = 10.0        # giây, dùng khi Server không gửi timeout hợp lệ
MAX_TIMEOUT = 120.0           # giây, trần tuyệt đối để một lệnh không treo Agent mãi
MAX_YC_LEN = 64               # độ dài tối đa của mã yêu cầu

ERR_NOT_WHITELISTED = 6
ERR_TIMEOUT = 7
ERR_BAD_REQUEST = 4

_YC_OK = re.compile(r"^[A-Za-z0-9_.:-]{1,%d}$" % MAX_YC_LEN)


def load_whitelist(path: str = WHITELIST_PATH) -> dict[str, list[str]]:
    """
    Đọc whitelist.json -> {ma_lenh: [argv...]}.
    Mục sai định dạng (không phải list chuỗi không rỗng) bị bỏ qua.
    Lỗi đọc tệp -> trả về dict rỗng (từ chối mọi lệnh = hướng an toàn).
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        logging.error("Không đọc được whitelist %s: %s", path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for key, argv in raw.items():
        if (
            isinstance(key, str)
            and isinstance(argv, list)
            and argv
            and all(isinstance(a, str) for a in argv)
        ):
            out[key] = argv
    return out


def truncate_output(text: str, limit: int = MAX_OUTPUT_BYTES) -> str:
    """Cắt chuỗi sao cho phần mã hóa UTF-8 không quá `limit` byte (không cắt giữa ký tự)."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore")


def _parse_timeout(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_TIMEOUT
    if value != value or value <= 0:  # NaN hoặc không dương
        return DEFAULT_TIMEOUT
    return min(float(value), MAX_TIMEOUT)


def _resolve_argv(argv: list[str]) -> list[str]:
    """
    'python' / 'python3' trong whitelist -> dùng đúng trình thông dịch đang chạy Agent,
    để chạy được cả khi máy chỉ có `python3` hoặc Agent nằm trong venv.
    """
    if argv and argv[0].lower() in ("python", "python3"):
        return [sys.executable or argv[0], *argv[1:]]
    return argv


def _err_line(code: int, message: str, ma_yc: str | None) -> bytes:
    suffix = f" (ma_yc={ma_yc})" if ma_yc else ""
    return encode_line(f"ERR|{code}|{message}{suffix}")


def execute_run(arg: str, whitelist: dict[str, list[str]] | None = None) -> bytes:
    """
    Xử lý phần JSON của một thông điệp RUN và trả về dòng phản hồi (bytes, có '\n'):
    RESULT|{...} hoặc ERR|6|... / ERR|7|... / ERR|4|...
    Hàm này chặn (blocking) tới khi lệnh xong hoặc quá timeout -> gọi từ luồng riêng.
    """
    if whitelist is None:
        whitelist = load_whitelist()

    try:
        req = parse_json_arg(arg)
    except (ValueError, TypeError):
        return _err_line(ERR_BAD_REQUEST, "RUN sai định dạng JSON", None)

    ma_yc = req.get("ma_yc")
    if not isinstance(ma_yc, str) or not _YC_OK.match(ma_yc):
        return _err_line(ERR_BAD_REQUEST, "RUN thiếu hoặc sai ma_yc", None)

    ma_lenh = req.get("ma_lenh")
    argv = whitelist.get(ma_lenh) if isinstance(ma_lenh, str) else None
    if argv is None:
        logging.warning("Từ chối mã lệnh ngoài whitelist: %r", ma_lenh)
        return _err_line(ERR_NOT_WHITELISTED, "Mã lệnh không nằm trong danh sách trắng", ma_yc)

    timeout = _parse_timeout(req.get("timeout", DEFAULT_TIMEOUT))
    logging.info("[RUN] %s (ma_yc=%s, timeout=%.1fs)", ma_lenh, ma_yc, timeout)

    try:
        proc = subprocess.run(
            _resolve_argv(argv),
            timeout=timeout,
            capture_output=True,
            text=True,
            errors="replace",
            shell=False,
            stdin=subprocess.DEVNULL,
        )
        exit_code = proc.returncode
        output = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        logging.warning("Lệnh %s quá %.1fs (ma_yc=%s)", ma_lenh, timeout, ma_yc)
        return _err_line(ERR_TIMEOUT, f"Lệnh chạy quá thời gian cho phép ({timeout:g}s)", ma_yc)
    except (OSError, ValueError) as exc:
        # Không khởi chạy được tiến trình (thiếu tệp thực thi, ...) -> mã thoát 127
        exit_code = 127
        output = f"Không chạy được lệnh: {exc}"

    return encode_cmd(
        "RESULT",
        {"ma_yc": ma_yc, "ma_thoat": exit_code, "dau_ra": truncate_output(output)},
    )


def handle_run(arg: str, sock: socket.socket, send_lock: threading.Lock) -> None:
    """
    Chạy một RUN và gửi phản hồi về Server. Được gọi trong luồng riêng (xem
    `start_run_thread`) để vòng nhận của Agent không bị chặn khi lệnh chạy lâu.
    """
    try:
        reply = execute_run(arg)
    except Exception:  # không để lỗi bất ngờ làm chết luồng mà Server chờ mãi
        logging.exception("Lỗi không mong đợi khi chạy RUN")
        reply = _err_line(ERR_BAD_REQUEST, "Lỗi nội bộ Agent khi chạy lệnh", None)
    try:
        with send_lock:
            sock.sendall(reply)
    except OSError as exc:
        logging.warning("Không gửi được kết quả RUN: %s", exc)


def start_run_thread(arg: str, sock: socket.socket, send_lock: threading.Lock) -> threading.Thread:
    t = threading.Thread(
        target=handle_run, args=(arg, sock, send_lock), name="RunThread", daemon=True
    )
    t.start()
    return t