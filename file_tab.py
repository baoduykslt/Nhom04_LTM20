# file_tab.py
# Thành viên 5 - Trần Thị Mỹ Hậu: Tab "Gửi tệp" của máy quản lý.

import asyncio
import json
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


class FileTab:
    def __init__(self, parent, bridge: dict, get_online):
        self.bridge = bridge          # {"loop": ..., "core": ...} do server điền
        self.get_online = get_online  # hàm trả về danh sách máy đang chạy
        self.path = ""
        self.rows: dict[str, str] = {}  # tên máy -> id dòng trong bảng

        top = ttk.Frame(parent, padding=8)
        top.pack(fill="x")
        ttk.Button(top, text="Chọn tệp...", command=self.choose).pack(side="left")
        self.path_label = ttk.Label(top, text="Chưa chọn tệp (tối đa 10 MB)")
        self.path_label.pack(side="left", padx=8)

        mid = ttk.Frame(parent, padding=8)
        mid.pack(fill="x")
        self.machines = tk.Listbox(mid, selectmode=tk.MULTIPLE, height=8,
                                   exportselection=False)
        self.machines.pack(side="left", fill="x", expand=True)
        buttons = ttk.Frame(mid, padding=(8, 0))
        buttons.pack(side="left", fill="y")
        ttk.Button(buttons, text="Làm mới", command=self.refresh).pack(fill="x")
        ttk.Button(buttons, text="Chọn tất cả",
                   command=lambda: self.machines.select_set(0, tk.END)).pack(fill="x", pady=4)
        ttk.Button(buttons, text="Gửi tệp", command=self.send).pack(fill="x")

        self.progress = ttk.Progressbar(parent)
        self.progress.pack(fill="x", padx=8)

        self.table = ttk.Treeview(parent, columns=("may", "tep", "tt"), show="headings")
        for col, title, width in (("may", "Máy", 100), ("tep", "Tệp", 220),
                                  ("tt", "Trạng thái", 420)):
            self.table.heading(col, text=title)
            self.table.column(col, width=width)
        self.table.pack(fill="both", expand=True, padx=8, pady=8)

    def choose(self):
        path = filedialog.askopenfilename(title="Chọn tệp nhỏ để gửi")
        if path:
            self.path = path
            self.path_label.configure(text=path)
            self.refresh()

    def refresh(self):
        self.machines.delete(0, tk.END)
        for name in sorted(self.get_online()):
            self.machines.insert(tk.END, name)

    def send(self):
        targets = [self.machines.get(i) for i in self.machines.curselection()]
        if not self.path or not targets:
            messagebox.showwarning("Thiếu thông tin", "Hãy chọn tệp và ít nhất một máy.")
            return
        if "core" not in self.bridge:
            messagebox.showerror("Lỗi", "Server chưa sẵn sàng.")
            return
        self.table.delete(*self.table.get_children())
        self.rows = {}
        self.done = 0
        self.progress.configure(maximum=len(targets), value=0)
        for may in targets:
            self.rows[may] = self.table.insert(
                "", tk.END, values=(may, os.path.basename(self.path), "Đang gửi..."))
        # tkinter chạy ở luồng chính, mạng ở luồng asyncio -> phải dùng threadsafe
        asyncio.run_coroutine_threadsafe(
            self.bridge["core"].send_file(targets, self.path), self.bridge["loop"])

    def _set(self, may: str, status: str):
        row = self.rows.get(may)
        if not row:
            return
        current = self.table.set(row, "tt")
        if current.startswith(("Thành công", "Lỗi")):
            return  # đã có kết quả cuối, không ghi đè
        self.table.set(row, "tt", status)
        if status.startswith(("Thành công", "Lỗi")):
            self.done += 1
            self.progress.configure(value=self.done)

    def on_event(self, event: str, payload: dict):
        may = payload.get("may", "")
        if event == "FILE_ACK":
            try:
                ok = json.loads(payload.get("raw", "")).get("trang_thai") == "OK"
            except (ValueError, AttributeError):
                ok = False
            self._set(may, "Thành công (đúng SHA-256)" if ok else "Lỗi: FILE_ACK sai")
        elif event == "FILE_STATUS":
            self._set(may, payload.get("text", ""))
        elif event == "AGENT_ERR" and payload.get("raw", "").startswith("8|"):
            self._set(may, "Lỗi: " + payload["raw"][2:])
