# protocol.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Kế thừa từ Bài tập 7 (Phạm Huy Hoàng) và mở rộng cho LTM20 (Dương Bảo Duy, Trần Thị Mỹ Hậu).
#
# Lệnh chạy: module dùng chung, được import bởi manager_server.py, agent_app.py và bộ kiểm thử.

import asyncio
import json
import socket
import struct

MAX_LINE = 64 * 1024       # 64 KB - trần một dòng giao thức TCP
MAX_DGRAM = 1200           # 1200 byte - trần một datagram UDP
MAX_CONTENT = 1000         # 1000 byte - trần nội dung một tin chat
MAX_NAME = 20              # 20 ký tự - trần độ dài tên máy / tài khoản
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB - trần tệp nhỏ gửi qua LTM20
MAX_RESULT_OUTPUT = 4096           # 4 KB - trần đầu ra lệnh RUN (Thành viên 3) 

def split_lines(buf: bytes, strict: bool = False):
    """
    Tách các dòng hoàn chỉnh kết thúc bằng b"\\n" ra khỏi bộ đệm nhị phân.
    Trả về (danh sách dòng đã giải mã, phần byte dư chưa đủ dòng).
    """
    *lines, rest = buf.split(b"\n")
    if len(rest) > MAX_LINE:
        raise ValueError(f"Dòng vượt quá giới hạn {MAX_LINE} byte")
    out = []
    for raw in lines:
        raw = raw.rstrip(b"\r")
        if len(raw) > MAX_LINE:
            raise ValueError(f"Dòng vượt quá giới hạn {MAX_LINE} byte")
        out.append(raw.decode("utf-8", errors="strict" if strict else "replace"))
    return out, rest


def encode_line(text: str) -> bytes:
    """Đóng gói một thông điệp dạng dòng UTF-8 kết thúc bằng '\\n'."""
    return (text + "\n").encode("utf-8")


def encode_cmd(cmd: str, payload: dict | None = None) -> bytes:
    """Đóng gói thông điệp LTM20 dạng CMD|<JSON>\\n."""
    if payload is None:
        return encode_line(cmd)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    raw = encode_line(f"{cmd}|{body}")
    if len(raw) > MAX_LINE:
        raise ValueError(f"Thông điệp {cmd} vượt quá giới hạn {MAX_LINE} byte")
    return raw


def parse_cmd(line: str) -> tuple[str, str]:
    """Tách dòng thành (cmd, arg). Giữ nguyên phần arg để phân tích tiếp."""
    line = line.rstrip("\r\n")
    cmd, _, arg = line.partition("|")
    return cmd.strip().upper(), arg


def parse_json_arg(arg: str) -> dict:
    """Giải mã phần JSON sau dấu '|' của thông điệp LTM20."""
    data = json.loads(arg)
    if not isinstance(data, dict):
        raise ValueError("Dữ liệu JSON phải là một đối tượng (dict)")
    return data


def validate_text(text: str, limit: int = MAX_CONTENT) -> str | None:
    """Kiểm tra nội dung văn bản (không rỗng, không chứa xuống dòng, không quá limit byte)."""
    if not text:
        return "Nội dung không được để trống"
    if "\n" in text or "\r" in text:
        return "Nội dung không được chứa ký tự xuống dòng"
    if len(text.encode("utf-8")) > limit:
        return f"Nội dung vượt quá {limit} byte"
    return None


# --- Khung nhị phân tiền tố độ dài 4 byte (!I) cho truyền tệp (FILE) ---

def pack_bytes_frame(data: bytes) -> bytes:
    """Đóng khung dữ liệu nhị phân với tiền tố độ dài 4 byte (!I)."""
    if len(data) > MAX_FILE_SIZE:
        raise ValueError(f"Dữ liệu tệp vượt quá {MAX_FILE_SIZE} byte")
    return struct.pack("!I", len(data)) + data


def send_bytes_frame_sync(sock: socket.socket, data: bytes):
    """Gửi một khung nhị phân !I qua socket đồng bộ (dùng ở Agent hoặc test)."""
    sock.sendall(pack_bytes_frame(data))


def recv_exactly_sync(sock: socket.socket, n: int) -> bytes:
    """Đọc chính xác n byte từ socket đồng bộ; trả về b'' nếu EOF trước khi đủ."""
    chunks = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise EOFError("Kết nối đóng trước khi nhận đủ dữ liệu nhị phân")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def recv_bytes_frame_sync(sock: socket.socket) -> bytes:
    """Nhận một khung nhị phân !I từ socket đồng bộ."""
    header = recv_exactly_sync(sock, 4)
    (length,) = struct.unpack("!I", header)
    if length > MAX_FILE_SIZE:
        raise ValueError(f"Kích thước khung {length} vượt giới hạn {MAX_FILE_SIZE}")
    return recv_exactly_sync(sock, length)


async def recv_bytes_frame_async(reader: asyncio.StreamReader) -> bytes:
    """Nhận một khung nhị phân !I trên asyncio.StreamReader."""
    header = await reader.readexactly(4)
    (length,) = struct.unpack("!I", header)
    if length > MAX_FILE_SIZE:
        raise ValueError(f"Kích thước khung {length} vượt giới hạn {MAX_FILE_SIZE}")
    return await reader.readexactly(length)
