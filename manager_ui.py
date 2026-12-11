# manager_ui.py
# Nhóm 04 - Lập trình mạng - HK1 2026-2027
# Khung giao diện tkinter cho Máy quản lý (luồng chính, nhận sự kiện qua Queue + root.after).

import json
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk


def start_manager_ui(ui_queue: queue.Queue, stop_event: threading.Event):
    root = tk.Tk()
    root.title("LTM20 - Quản lý phòng máy (Nhóm 04)")
    root.geometry("920x620")

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=8, pady=8)

    # Tab 1: Sơ đồ phòng máy (Phạm Huy Hoàng)
    tab_room = ttk.Frame(notebook)
    notebook.add(tab_room, text="Sơ đồ phòng máy")
    room_grid_frame = ttk.Frame(tab_room, padding=10)
    room_grid_frame.pack(fill="both", expand=True)

    machine_buttons: dict[str, tk.Button] = {}
    if os.path.exists("config_room.json"):
        with open("config_room.json", "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for name, (r, c) in cfg.get("machines", {}).items():
            btn = tk.Button(
                room_grid_frame,
                text=f"{name}\n(Chưa kết nối)",
                width=14,
                height=3,
                bg="#D3D3D3",
            )
            btn.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
            machine_buttons[name] = btn

    # Tab 2: Thông báo & Chat (Võ Thị Trường Vi)
    tab_chat = ttk.Frame(notebook)
    notebook.add(tab_chat, text="Thông báo & Chat")
    chat_log = tk.Text(tab_chat, state="disabled", height=20)
    chat_log.pack(fill="both", expand=True, padx=8, pady=8)

    # Tab 3: Chạy lệnh từ xa (Nguyễn Khánh Hưng)
    tab_cmd = ttk.Frame(notebook)
    notebook.add(tab_cmd, text="Chạy lệnh từ xa")
    ttk.Label(tab_cmd, text="TODO (Hưng): Danh sách mã lệnh whitelist, nút chạy song song & bảng kết quả.").pack(pady=20)

    # Tab 4: Gửi tệp (Trần Thị Mỹ Hậu)
    tab_file = ttk.Frame(notebook)
    notebook.add(tab_file, text="Gửi tệp")
    ttk.Label(tab_file, text="TODO (Hậu): Chọn tệp nhỏ, gửi khung !I, kiểm tra SHA-256 & tiến độ.").pack(pady=20)

    def append_log(msg: str):
        chat_log.configure(state="normal")
        chat_log.insert("end", msg + "\n")
        chat_log.see("end")
        chat_log.configure(state="disabled")

    def poll_queue():
        try:
            while True:
                ev_type, payload = ui_queue.get_nowait()
                if ev_type == "AGENT_UPDATE":
                    may = payload.get("may", "")
                    st = payload.get("status", "offline")
                    if may in machine_buttons:
                        color = "#90EE90" if st == "online" else "#D3D3D3"
                        label = "Đang chạy" if st == "online" else "Mất liên lạc"
                        machine_buttons[may].configure(bg=color, text=f"{may}\n({label})")
                elif ev_type == "CHAT_LOG":
                    append_log(payload.get("text", ""))
                elif ev_type == "AGENT_REPLY":
                    append_log(f"[{payload.get('may')}] {payload.get('raw')}")
        except queue.Empty:
            pass
        if not stop_event.is_set():
            root.after(50, poll_queue)

    def on_close():
        stop_event.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(50, poll_queue)
    root.mainloop()
