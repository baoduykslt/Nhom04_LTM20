# chat_logic.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Kế thừa logic phòng chat thuần từ Bài tập 7 (udp_chat_server.py) cho LTM20.
# Phụ trách phát triển tiếp: Võ Thị Trường Vi (NOTICE / REPLY / Chat 2 chiều).

from protocol import MAX_NAME, validate_text

RESERVED = {"all", "server"}


def validate_name(raw: str) -> tuple[str | None, str | None]:
    """Kiểm tra tên đăng nhập/tên máy hợp lệ theo quy ước BT7."""
    name = raw.strip()
    if not name or len(name) > MAX_NAME:
        return None, "ERR|2|Tên không hợp lệ"
    if "|" in name:
        return None, "ERR|2|Tên không hợp lệ"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return None, "ERR|2|Tên không hợp lệ"
    if name.lower() in RESERVED:
        return None, "ERR|1|Tên đã tồn tại"
    return name, None


class ChatRoomState:
    """
    Quản lý danh sách phiên chat thuần (không chạm socket), dùng chung cho
    các lệnh LOGIN, MSG, WHO, PING, QUIT kế thừa từ Bài tập 7.
    """

    def __init__(self):
        self.clients: dict[tuple, dict] = {}

    def handle_line(self, line: str, addr: tuple) -> list[tuple[str, tuple]]:
        line = line.rstrip("\r\n")
        if not line.strip():
            return []

        cmd, _, arg = line.partition("|")

        if cmd == "LOGIN":
            if addr in self.clients:
                return [("OK|Chào " + self.clients[addr]["name"], addr)]
            name, err = validate_name(arg)
            if err:
                return [(err, addr)]
            for info in self.clients.values():
                if info["name"].lower() == name.lower():
                    return [("ERR|1|Tên đã tồn tại", addr)]
            self.clients[addr] = {"name": name}
            out = [("OK|Chào " + name, addr)]
            for a in self.clients:
                if a != addr:
                    out.append((f"SYS|{name} vào phòng", a))
            return out

        if addr not in self.clients:
            if cmd == "PING":
                return [(f"PONG|{arg}", addr)]
            return [("ERR|3|Chưa đăng nhập", addr)]

        cur_name = self.clients[addr]["name"]

        if cmd == "MSG":
            target, sep, text = arg.partition("|")
            if not sep or not target or not text:
                return [("ERR|4|Thiếu người nhận hoặc nội dung", addr)]
            text_err = validate_text(text)
            if text_err:
                return [(f"ERR|4|{text_err}", addr)]

            if target == "all":
                out = [("OK|Đã gửi", addr)]
                for a in self.clients:
                    if a != addr:
                        out.append((f"FROM|{cur_name}|all|{text}", a))
                return out

            target_addr = None
            for a, info in self.clients.items():
                if info["name"].lower() == target.lower():
                    target_addr = a
                    break
            if target_addr is None:
                return [("ERR|5|Người nhận không trực tuyến", addr)]
            return [
                ("OK|Đã gửi", addr),
                (f"FROM|{cur_name}|{target}|{text}", target_addr),
            ]

        if cmd == "WHO":
            names = sorted(info["name"] for info in self.clients.values())
            return [("WHO|" + ",".join(names), addr)]

        if cmd == "PING":
            return [(f"PONG|{arg}", addr)]

        if cmd == "QUIT":
            out = [("BYE", addr)]
            del self.clients[addr]
            for a in self.clients:
                out.append((f"SYS|{cur_name} đã rời phòng", a))
            return out

        return [("ERR|4|Lệnh không hợp lệ", addr)]

    def do_quit(self, addr: tuple) -> list[tuple[str, tuple]]:
        info = self.clients.pop(addr, None)
        if info is None:
            return []
        name = info["name"]
        return [(f"SYS|{name} đã rời phòng", a) for a in self.clients]
