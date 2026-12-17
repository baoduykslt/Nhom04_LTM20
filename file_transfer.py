# file_transfer.py
# Thành viên 5 - Trần Thị Mỹ Hậu: logic truyền tệp nhỏ FILE / FILE_ACK.
# Chỉ chứa hàm xử lý (không giao diện) để dễ kiểm thử.

import hashlib
import os
import tempfile

from protocol import MAX_FILE_SIZE, encode_cmd, pack_bytes_frame

RECEIVE_DIR = "received_files"
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL",
                     *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}


def safe_filename(name) -> str:
    """Trả về tên tệp nếu an toàn, ngược lại ném ValueError."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Tên tệp rỗng")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError("Tên tệp chứa ký tự điều khiển")
    # Linux không coi '\\' là dấu phân cách nên phải đổi trước khi gọi basename
    if os.path.basename(name.replace("\\", "/")) != name or name in (".", ".."):
        raise ValueError("Tên tệp không được chứa đường dẫn")
    if any(ch in '<>:"|?*' for ch in name) or name.endswith((".", " ")):
        raise ValueError("Tên tệp chứa ký tự không hợp lệ")
    if name.split(".")[0].upper() in _WINDOWS_RESERVED:
        raise ValueError("Tên tệp trùng tên thiết bị của Windows")
    if len(name.encode("utf-8")) > 200:
        raise ValueError("Tên tệp quá dài")
    return name


def build_file_message(name: str, data: bytes) -> bytes:
    """Phía Manager: dòng FILE|{...} nối liền khung nhị phân !I."""
    safe_filename(name)
    header = encode_cmd("FILE", {
        "ten": name,
        "kich_thuoc": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    })
    return header + pack_bytes_frame(data)  # pack_bytes_frame tự chặn > 10 MB


def read_small_file(path: str) -> tuple[str, bytes]:
    """Đọc tệp cần gửi, từ chối tệp quá giới hạn."""
    with open(path, "rb") as f:
        data = f.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        raise ValueError("Tệp vượt quá 10 MB")
    return os.path.basename(path), data


def save_received(meta: dict, data: bytes, out_dir: str = RECEIVE_DIR) -> str:
    """Phía Agent: kiểm tra rồi ghi tệp (.part -> os.replace). Sai thì ném ValueError."""
    name = safe_filename(meta.get("ten"))
    if meta.get("kich_thuoc") != len(data):
        raise ValueError("Sai kích thước tệp")
    if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
        raise ValueError("Sai mã SHA-256")

    os.makedirs(out_dir, exist_ok=True)
    final_path = os.path.join(out_dir, name)
    # Tên tạm duy nhất: nhiều agent chạy chung thư mục không ghi đè lên nhau
    fd, part_path = tempfile.mkstemp(suffix=".part", dir=out_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(part_path, final_path)
    finally:
        if os.path.exists(part_path):
            os.remove(part_path)
    return final_path
