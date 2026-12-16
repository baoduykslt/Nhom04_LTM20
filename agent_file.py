# agent_file.py
# Thành viên 5 - Trần Thị Mỹ Hậu: phía Agent nhận khung nhị phân và trả FILE_ACK.

import logging
import socket
import struct
import threading

from file_transfer import RECEIVE_DIR, save_received
from protocol import MAX_FILE_SIZE, encode_cmd, encode_line, parse_json_arg


def _take(sock: socket.socket, buf: bytearray, n: int) -> bytes:
    """Lấy đúng n byte: dùng phần dư trong buf trước, thiếu mới đọc socket."""
    while len(buf) < n:
        chunk = sock.recv(65536)
        if not chunk:
            raise ConnectionError("Kết nối đóng khi đang nhận tệp")
        buf += chunk
    data = bytes(buf[:n])
    del buf[:n]
    return data


def handle_file(arg: str, sock: socket.socket, buf: bytearray,
                send_lock: threading.Lock, out_dir: str = RECEIVE_DIR):
    """Gọi NGAY sau khi đọc dòng FILE|{...}; khung !I là phần tiếp theo của luồng."""
    (length,) = struct.unpack("!I", _take(sock, buf, 4))
    if length > MAX_FILE_SIZE:
        # Không thể đọc bỏ an toàn -> ngắt để kết nối lại
        raise ConnectionError(f"Khung tệp quá lớn: {length} byte")
    data = _take(sock, buf, length)  # luôn đọc hết khung để không lệch luồng

    name = "?"
    try:
        meta = parse_json_arg(arg)
        name = str(meta.get("ten", "?"))
        path = save_received(meta, data, out_dir)
        reply = encode_cmd("FILE_ACK", {"ten": name, "trang_thai": "OK"})
        logging.info("[FILE] Đã lưu %s (%d byte)", path, length)
    except (ValueError, OSError) as exc:
        # repr(name) để ký tự xuống dòng không làm vỡ giao thức
        reply = encode_line(f"ERR|8|{name!r}: {exc}".replace("\n", " "))
        logging.warning("[FILE] Từ chối %r: %s", name, exc)
    with send_lock:
        sock.sendall(reply)
