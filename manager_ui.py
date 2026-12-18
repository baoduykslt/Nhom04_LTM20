# manager_ui.py
# Nhom 04 - Lap trinh mang - HK1 2026-2027

import asyncio
import csv
import json
import os
import queue
import threading
import tkinter as tk

from tkinter import ttk, filedialog, messagebox
from datetime import datetime

from file_tab import FileTab
from protocol import validate_text


def start_manager_ui(
    ui_queue: queue.Queue,
    stop_event: threading.Event,
    bridge=None,
    send_cb=None
):
    root = tk.Tk()
    root.title("LTM20 - Quản lý phòng máy (Nhóm 04)")
    root.geometry("1050x720")
    root.minsize(850, 600)

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=8, pady=8)

    # ==================================================
    # TAB 1: SO DO PHONG MAY
    # ==================================================

    tab_room = ttk.Frame(notebook)
    notebook.add(tab_room, text="Sơ đồ phòng máy")

    # Luu nut va du lieu cac may
    machine_buttons: dict[str, tk.Button] = {}
    machine_data: dict[str, dict] = {}

    # ==================================================
    # THONG KE
    # ==================================================

    stats_frame = ttk.Frame(tab_room, padding=10)
    stats_frame.pack(fill="x")

    online_label = ttk.Label(
        stats_frame,
        text="Máy online: 0",
        font=("Arial", 12, "bold")
    )
    online_label.pack(side="left", padx=10)

    total_label = ttk.Label(
        stats_frame,
        text="Tổng số máy: 0",
        font=("Arial", 12, "bold")
    )
    total_label.pack(side="left", padx=10)

    # Nut xuat CSV
    export_button = ttk.Button(
        stats_frame,
        text="Xuất danh sách CSV"
    )
    export_button.pack(side="right", padx=10)

    def toggle_focus(locked: bool):
        if bridge is None or "core" not in bridge or "loop" not in bridge:
            messagebox.showerror("Lỗi", "Server chưa sẵn sàng.")
            return
        asyncio.run_coroutine_threadsafe(
            bridge["core"].set_focus_lock("all", locked),
            bridge["loop"],
        )
        msg = "Đã bật chế độ Tập trung lên bảng cho các máy online." if locked else "Đã tắt chế độ Tập trung lên bảng."
        append_log(f"[HỆ THỐNG] {msg}", "sys")

    ttk.Button(
        stats_frame,
        text="Mở khóa tập trung",
        command=lambda: toggle_focus(False),
    ).pack(side="right", padx=4)

    ttk.Button(
        stats_frame,
        text="Khóa tập trung",
        command=lambda: toggle_focus(True),
    ).pack(side="right", padx=4)

    # ==================================================
    # DOC CAU HINH PHONG MAY
    # ==================================================

    cfg = {
        "room_name": "PhongMay_A101",
        "rows": 4,
        "cols": 5,
        "machines": {}
    }

    try:
        if os.path.exists("config_room.json"):
            with open(
                "config_room.json",
                "r",
                encoding="utf-8"
            ) as file:
                cfg = json.load(file)

    except (OSError, json.JSONDecodeError) as exc:
        messagebox.showerror(
            "Loi cau hinh",
            f"Khong doc duoc config_room.json:\n{exc}"
        )

    configured_machines = cfg.get("machines", {})

    room_rows = int(cfg.get("rows", 4))
    room_cols = int(cfg.get("cols", 5))

    # Tao du lieu mac dinh cho cac may da cau hinh
    for name in configured_machines:
        machine_data[name] = {
            "may": name,
            "status": "offline",
            "last_seen_display": "Chua ket noi"
        }

    # ==================================================
    # DANH SACH MAY LA
    # ==================================================

    unknown_frame = ttk.LabelFrame(
        tab_room,
        text="May chua co trong cau hinh",
        padding=10
    )
    unknown_frame.pack(
        fill="x",
        padx=10,
        pady=8
    )

    unknown_list = tk.Listbox(
        unknown_frame,
        height=4,
        font=("Arial", 10),
        selectmode=tk.SINGLE
    )
    unknown_list.pack(
        fill="x",
        expand=True
    )

    # ==================================================
    # LUOI MAY
    # ==================================================

    room_grid_frame = ttk.LabelFrame(
        tab_room,
        text=cfg.get("room_name", "Phong may"),
        padding=10
    )
    room_grid_frame.pack(
        fill="both",
        expand=True,
        padx=10,
        pady=8
    )

    # Tao nut may theo config_room.json
    for name, position in configured_machines.items():

        try:
            r, c = position
        except (TypeError, ValueError):
            continue

        btn = tk.Button(
            room_grid_frame,
            text=f"{name}\n(Chua ket noi)",
            width=14,
            height=3,
            bg="#D3D3D3",
            activebackground="#90EE90",
            font=("Arial", 9, "bold")
        )

        btn.grid(
            row=r,
            column=c,
            padx=6,
            pady=6,
            sticky="nsew"
        )

        machine_buttons[name] = btn

    # Chia deu kich thuoc cac cot
    for c in range(room_cols):
        room_grid_frame.columnconfigure(
            c,
            weight=1
        )

    for r in range(room_rows):
        room_grid_frame.rowconfigure(
            r,
            weight=1
        )

    # ==================================================
    # HAM CAP NHAT THONG KE
    # ==================================================

    def update_statistics():

        online_count = sum(
            1
            for data in machine_data.values()
            if data.get("status") == "online"
        )

        # Tong may = may da cau hinh + may la da phat hien
        all_machines = (
            set(configured_machines.keys())
            | set(machine_data.keys())
        )

        total_count = len(all_machines)

        online_label.configure(
            text=f"Máy online: {online_count}"
        )

        total_label.configure(
            text=f"Tổng số máy: {total_count}"
        )

    # ==================================================
    # HAM HIEN THI CHI TIET MAY
    # ==================================================

    def show_machine_detail(may):

        data = machine_data.get(may, {})

        detail = tk.Toplevel(root)
        detail.title(f"Chi tiet may {may}")
        detail.geometry("460x460")
        detail.resizable(False, False)
        detail.transient(root)

        ttk.Label(
            detail,
            text=f"THONG TIN MAY {may}",
            font=("Arial", 14, "bold")
        ).pack(pady=15)

        fields = [
            ("Ma may", "may"),
            ("Nguoi dung", "user"),
            ("Dia chi IP", "ip"),
            ("He dieu hanh", "os"),
            ("Phien ban Python", "python"),
            ("Dia trong (GB)", "dia_trong"),
            ("Uptime (giay)", "uptime"),
            ("Trang thai", "status"),
        ]

        info_frame = ttk.Frame(
            detail,
            padding=10
        )
        info_frame.pack(
            fill="both",
            expand=True
        )

        for row, (label, key) in enumerate(fields):

            ttk.Label(
                info_frame,
                text=label + ":",
                font=("Arial", 10, "bold")
            ).grid(
                row=row,
                column=0,
                sticky="w",
                padx=8,
                pady=7
            )

            value = data.get(
                key,
                "Chua co du lieu"
            )

            if value is None or value == "":
                value = "Chua co du lieu"

            ttk.Label(
                info_frame,
                text=str(value)
            ).grid(
                row=row,
                column=1,
                sticky="w",
                padx=8,
                pady=7
            )

        last_seen = data.get(
            "last_seen_display",
            "Chua co du lieu"
        )

        ttk.Label(
            info_frame,
            text="Lan cuoi thay:",
            font=("Arial", 10, "bold")
        ).grid(
            row=len(fields),
            column=0,
            sticky="w",
            padx=8,
            pady=7
        )

        ttk.Label(
            info_frame,
            text=str(last_seen)
        ).grid(
            row=len(fields),
            column=1,
            sticky="w",
            padx=8,
            pady=7
        )

        ttk.Button(
            detail,
            text="Dong",
            command=detail.destroy
        ).pack(pady=10)

    # ==================================================
    # CAP NHAT GIAO DIEN MAY LA
    # ==================================================

    def update_unknown_machine(may, status):

        # Tim may trong Listbox
        names = list(
            unknown_list.get(0, tk.END)
        )

        if may not in names:
            unknown_list.insert(
                tk.END,
                may
            )

            index = unknown_list.size() - 1

        else:
            index = names.index(may)

        # Cap nhat mau trang thai
        if status == "online":
            color = "#90EE90"
        else:
            color = "#D3D3D3"

        unknown_list.itemconfigure(
            index,
            background=color,
            foreground="black"
        )

    # Nhan dup vao may la de xem chi tiet
    def show_unknown_detail(event):

        selection = unknown_list.curselection()

        if selection:
            index = selection[0]
            may = unknown_list.get(index)

            show_machine_detail(may)

        return "break"

    unknown_list.bind(
        "<Double-Button-1>",
        show_unknown_detail
    )

    # ==================================================
    # HAM XUAT CSV
    # ==================================================

    def export_csv():

        file_path = filedialog.asksaveasfilename(
            title="Xuat danh sach may",
            defaultextension=".csv",
            filetypes=[
                ("CSV files", "*.csv")
            ]
        )

        if not file_path:
            return

        columns = [
            "May",
            "User",
            "IP",
            "OS",
            "Python",
            "DiaTrong_GB",
            "TrangThai",
            "LanCuoiThay"
        ]

        try:
            with open(
                file_path,
                "w",
                newline="",
                encoding="utf-8-sig"
            ) as file:

                writer = csv.writer(file)

                writer.writerow(columns)

                all_machines = (
                    set(configured_machines.keys())
                    | set(machine_data.keys())
                )

                for may in sorted(all_machines):

                    data = machine_data.get(
                        may,
                        {}
                    )

                    writer.writerow([
                        may,
                        data.get("user", ""),
                        data.get("ip", ""),
                        data.get("os", ""),
                        data.get("python", ""),
                        data.get("dia_trong", ""),
                        data.get("status", "offline"),
                        data.get("last_seen_display", "")
                    ])

            messagebox.showinfo(
                "Thanh cong",
                "Da xuat danh sach may ra CSV!"
            )

        except OSError as exc:

            messagebox.showerror(
                "Loi",
                f"Khong the xuat CSV:\n{exc}"
            )

    export_button.configure(
        command=export_csv
    )

    # ==================================================
    # GAN SU KIEN CHO NUT MAY
    # ==================================================

    for may, button in machine_buttons.items():

        button.configure(
            command=lambda name=may: show_machine_detail(name)
        )

    # ==================================================
    # TAB 2: CHAT
    # ==================================================

    tab_chat = ttk.Frame(notebook)

    notebook.add(
        tab_chat,
        text="Thông báo & Chat"
    )

    # ---- Cot trai: chon may nhan ----
    target_frame = ttk.LabelFrame(
        tab_chat,
        text="May nhan",
        padding=6
    )
    target_frame.pack(
        side="left",
        fill="y",
        padx=8,
        pady=8
    )

    send_all_var = tk.BooleanVar(value=True)
    target_names: list[str] = []

    target_list = tk.Listbox(
        target_frame,
        selectmode=tk.EXTENDED,
        exportselection=False,
        width=20,
        height=18,
        state="disabled"
    )

    def toggle_all_targets():
        target_list.configure(
            state="disabled" if send_all_var.get() else "normal"
        )

    ttk.Checkbutton(
        target_frame,
        text="Tat ca may dang chay",
        variable=send_all_var,
        command=toggle_all_targets
    ).pack(anchor="w")

    target_list.pack(
        fill="y",
        expand=True,
        pady=(6, 0)
    )

    def refresh_target_list():

        keep = {
            target_names[i]
            for i in target_list.curselection()
            if i < len(target_names)
        }

        names = sorted(
            set(configured_machines) | set(machine_data)
        )

        target_names[:] = names

        target_list.configure(state="normal")
        target_list.delete(0, tk.END)

        for i, name in enumerate(names):

            online = machine_data.get(name, {}).get("status") == "online"

            target_list.insert(
                tk.END,
                f"{name} ({'online' if online else 'offline'})"
            )

            target_list.itemconfigure(
                i,
                background="#90EE90" if online else "#D3D3D3"
            )

            if name in keep:
                target_list.selection_set(i)

        toggle_all_targets()

    # ---- Cot phai: lich su + o nhap ----
    chat_right = ttk.Frame(tab_chat)
    chat_right.pack(
        side="left",
        fill="both",
        expand=True,
        padx=(0, 8),
        pady=8
    )

    chat_log = tk.Text(
        chat_right,
        state="disabled",
        height=20,
        wrap="word",
        font=("Arial", 10)
    )

    chat_log.tag_configure("notice", foreground="#0b5394")
    chat_log.tag_configure("chat", foreground="#7f6000")
    chat_log.tag_configure(
        "reply",
        foreground="#38761d",
        font=("Arial", 10, "bold")
    )
    chat_log.tag_configure("sys", foreground="#777777")

    chat_log.pack(
        fill="both",
        expand=True
    )

    chat_bar = ttk.Frame(chat_right)
    chat_bar.pack(
        fill="x",
        pady=(8, 0)
    )

    chat_entry = ttk.Entry(chat_bar)
    chat_entry.pack(
        side="left",
        fill="x",
        expand=True
    )

    def send_from_entry(loai: str):

        text = chat_entry.get().strip()

        err = validate_text(text)

        if err:
            messagebox.showwarning("Noi dung khong hop le", err)
            return

        if send_all_var.get():
            targets = "all"
        else:
            targets = [
                target_names[i]
                for i in target_list.curselection()
            ]

        if not targets:
            messagebox.showwarning(
                "Chua chon may",
                "Hay chon it nhat mot may hoac tich 'Tat ca may dang chay'."
            )
            return

        if send_cb is None or send_cb(targets, text, loai) is None:
            messagebox.showerror(
                "Loi",
                "Server chua san sang de gui."
            )
            return

        chat_entry.delete(0, "end")

    chat_entry.bind(
        "<Return>",
        lambda _e: send_from_entry("chat")
    )

    ttk.Button(
        chat_bar,
        text="Gui thong bao (NOTICE)",
        command=lambda: send_from_entry("notice")
    ).pack(side="left", padx=(6, 0))

    ttk.Button(
        chat_bar,
        text="Gui chat",
        command=lambda: send_from_entry("chat")
    ).pack(side="left", padx=(6, 0))

    refresh_target_list()

    # ==================================================
    # TAB 3: CHAY LENH
    # ==================================================

    tab_cmd = ttk.Frame(notebook)

    notebook.add(
        tab_cmd,
        text="Chạy lệnh từ xa"
    )

    # ---- Hung: chay lenh tu xa (RUN / RESULT) ----

    ALL_ONLINE = "Tat ca may dang chay"

    # Ma lenh lay tu whitelist.json (cung file Agent dung de kiem tra)
    try:
        from remote_cmd import load_whitelist
        whitelist_codes = sorted(load_whitelist().keys())
    except Exception:
        whitelist_codes = []

    # Nhom may: tat ca dang chay / theo hang trong config_room.json / tung may
    group_targets: dict[str, list[str] | None] = {ALL_ONLINE: None}
    for r in range(room_rows):
        members = sorted(
            n for n, pos in configured_machines.items()
            if isinstance(pos, (list, tuple)) and pos and pos[0] == r
        )
        if members:
            group_targets[f"Hang {r + 1} ({members[0]}-{members[-1]})"] = members
    for n in sorted(configured_machines):
        group_targets[f"May {n}"] = [n]

    cmd_top = ttk.Frame(tab_cmd, padding=8)
    cmd_top.pack(fill="x")

    ttk.Label(cmd_top, text="Ma lenh:").grid(row=0, column=0, sticky="w", padx=4)
    cmd_code_var = tk.StringVar(
        value=whitelist_codes[0] if whitelist_codes else ""
    )
    # De 'normal' (cho go tay) de co the thu ma lenh la -> Agent tra ERR|6
    cmd_code_box = ttk.Combobox(
        cmd_top,
        textvariable=cmd_code_var,
        values=whitelist_codes,
        width=18
    )
    cmd_code_box.grid(row=0, column=1, padx=4)

    ttk.Label(cmd_top, text="Nhom may:").grid(row=0, column=2, sticky="w", padx=4)
    cmd_group_var = tk.StringVar(value=ALL_ONLINE)
    cmd_group_box = ttk.Combobox(
        cmd_top,
        textvariable=cmd_group_var,
        values=list(group_targets.keys()),
        state="readonly",
        width=26
    )
    cmd_group_box.grid(row=0, column=3, padx=4)

    ttk.Label(cmd_top, text="Timeout (giay):").grid(row=0, column=4, sticky="w", padx=4)
    cmd_timeout_var = tk.StringVar(value="10")
    ttk.Entry(cmd_top, textvariable=cmd_timeout_var, width=6).grid(row=0, column=5, padx=4)

    run_button = ttk.Button(cmd_top, text="Chay lenh")
    run_button.grid(row=0, column=6, padx=8)

    cmd_status_var = tk.StringVar(value="San sang.")
    ttk.Label(tab_cmd, textvariable=cmd_status_var).pack(anchor="w", padx=12)

    cmd_tree_frame = ttk.Frame(tab_cmd)
    cmd_tree_frame.pack(fill="both", expand=True, padx=8, pady=8)

    cmd_tree = ttk.Treeview(
        cmd_tree_frame,
        columns=("may", "ma_thoat", "dau_ra"),
        show="headings"
    )
    cmd_tree.heading("may", text="May")
    cmd_tree.heading("ma_thoat", text="Ma thoat")
    cmd_tree.heading("dau_ra", text="Dau ra / Loi (bam 2 lan de xem day du)")
    cmd_tree.column("may", width=90, anchor="center", stretch=False)
    cmd_tree.column("ma_thoat", width=110, anchor="center", stretch=False)
    cmd_tree.column("dau_ra", width=650)
    cmd_scroll = ttk.Scrollbar(cmd_tree_frame, orient="vertical", command=cmd_tree.yview)
    cmd_tree.configure(yscrollcommand=cmd_scroll.set)
    cmd_tree.pack(side="left", fill="both", expand=True)
    cmd_scroll.pack(side="right", fill="y")

    cmd_full_output: dict[str, str] = {}   # may -> dau ra day du (de xem chi tiet)

    def set_cmd_row(may, exit_text, output):
        cmd_full_output[may] = output
        one_line = " | ".join(output.splitlines()) if output else ""
        if len(one_line) > 300:
            one_line = one_line[:300] + "..."
        values = (may, exit_text, one_line)
        if cmd_tree.exists(may):
            cmd_tree.item(may, values=values)
        else:
            cmd_tree.insert("", "end", iid=may, values=values)

    def show_cmd_detail(_event=None):
        sel = cmd_tree.selection()
        if not sel:
            return
        may = sel[0]
        win = tk.Toplevel(root)
        win.title(f"Ket qua {may}")
        win.geometry("640x360")
        txt = tk.Text(win, font=("Consolas", 10), wrap="word")
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", cmd_full_output.get(may, ""))
        txt.configure(state="disabled")

    cmd_tree.bind("<Double-1>", show_cmd_detail)

    def on_run_clicked():
        if bridge is None:
            messagebox.showerror("Loi", "Chua noi voi server (khong co bridge).")
            return

        ma_lenh = cmd_code_var.get().strip()
        if not ma_lenh:
            messagebox.showwarning("Thieu ma lenh", "Hay chon hoac nhap ma lenh.")
            return

        try:
            timeout = float(cmd_timeout_var.get().strip())
            if not (0 < timeout <= 120):
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "Timeout khong hop le",
                "Timeout phai la so trong khoang (0, 120] giay."
            )
            return

        targets = group_targets.get(cmd_group_var.get())
        if targets is None and not any(
            d.get("status") == "online" for d in machine_data.values()
        ):
            messagebox.showinfo("Khong co may", "Hien khong co may nao dang chay.")
            return

        run_button.configure(state="disabled")
        cmd_status_var.set(f"Dang chay '{ma_lenh}'...")
        try:
            fut = bridge.run_command(targets, ma_lenh, timeout)
        except Exception as exc:
            run_button.configure(state="normal")
            cmd_status_var.set("San sang.")
            messagebox.showerror("Loi", str(exc))
            return

        def on_done(f):
            # Chay o luong asyncio: chi duoc dua su kien vao ui_queue
            exc = f.exception()
            if exc is not None:
                ui_queue.put(("CMD_DONE", {"loi": str(exc)}))

        fut.add_done_callback(on_done)

    run_button.configure(command=on_run_clicked)

    # ==================================================
    # TAB 4: GUI TEP
    # ==================================================

    tab_file = ttk.Frame(notebook)

    notebook.add(
        tab_file,
        text="Gửi tệp"
    )

    file_tab = FileTab(
        tab_file,
        bridge if bridge is not None else {},
        lambda: [m for m, d in machine_data.items() if d.get("status") == "online"]
    )

    # ==================================================
    # HAM GHI CHAT
    # ==================================================

    def append_log(msg: str, tag: str = "sys"):

        chat_log.configure(
            state="normal"
        )

        chat_log.insert(
            "end",
            msg + "\n",
            tag
        )

        chat_log.see("end")

        chat_log.configure(
            state="disabled"
        )

    # ==================================================
    # XU LY QUEUE
    # ==================================================

    def poll_queue():

        try:
            while True:

                ev_type, payload = ui_queue.get_nowait()

                if not isinstance(payload, dict):
                    continue

                # --------------------------------------
                # SU KIEN CAP NHAT AGENT
                # --------------------------------------

                if ev_type == "AGENT_UPDATE":

                    may = payload.get(
                        "may",
                        ""
                    )

                    if not may:
                        continue

                    st = payload.get(
                        "status",
                        "offline"
                    )

                    info = payload.get(
                        "info",
                        {}
                    ) or {}

                    telemetry = payload.get(
                        "telemetry",
                        {}
                    ) or {}

                    if not isinstance(info, dict):
                        info = {}

                    if not isinstance(telemetry, dict):
                        telemetry = {}

                    # Tao du lieu neu may chua ton tai
                    if may not in machine_data:
                        machine_data[may] = {}

                    # Cap nhat thong tin
                    machine_data[may].update(info)

                    machine_data[may].update(telemetry)

                    machine_data[may]["may"] = may

                    machine_data[may]["status"] = st

                    # Chi cap nhat lan cuoi thay khi online
                    if st == "online":
                        machine_data[may]["last_seen_display"] = (
                            datetime.now().strftime(
                                "%d/%m/%Y %H:%M:%S"
                            )
                        )

                    elif not machine_data[may].get(
                        "last_seen_display"
                    ):
                        machine_data[may]["last_seen_display"] = (
                            "Chua co du lieu"
                        )

                    # ----------------------------------
                    # MAY CHUA CO TRONG CAU HINH
                    # ----------------------------------

                    if may not in configured_machines:

                        update_unknown_machine(
                            may,
                            st
                        )

                    # ----------------------------------
                    # CAP NHAT NUT MAY TREN LUOI
                    # ----------------------------------

                    if may in machine_buttons:

                        if st == "online":
                            color = "#90EE90"
                            label = "Đang chạy"
                        else:
                            color = "#D3D3D3"
                            label = "Mất liên lạc"

                        machine_buttons[may].configure(
                            bg=color,
                            text=f"{may}\n({label})"
                        )

                    # Cap nhat thong ke
                    update_statistics()

                    # Cap nhat danh sach may nhan thong bao
                    refresh_target_list()

                # --------------------------------------
                # SU KIEN CHAT
                # --------------------------------------

                elif ev_type == "CHAT_LOG":

                    append_log(
                        payload.get("text", "")
                    )

                # --------------------------------------
                # PHAN HOI AGENT
                # --------------------------------------

                elif ev_type == "AGENT_REPLY":

                    append_log(
                        f"[{payload.get('time', '')}] "
                        f"{payload.get('may')} tra loi: "
                        f"{payload.get('noi_dung') or payload.get('raw')}",
                        "reply"
                    )

                # --------------------------------------
                # CHAY LENH TU XA (RUN / RESULT)
                # --------------------------------------

                elif ev_type == "CMD_START":

                    cmd_tree.delete(*cmd_tree.get_children())
                    cmd_full_output.clear()
                    for name in payload.get("may", []):
                        set_cmd_row(name, "...", "Dang cho ket qua")
                    cmd_status_var.set(
                        f"Dang chay '{payload.get('ma_lenh')}' "
                        f"tren {payload.get('so_may', 0)} may..."
                    )

                elif ev_type == "CMD_RESULT":

                    ma_thoat = payload.get("ma_thoat")
                    trang_thai = payload.get("trang_thai", "")
                    exit_text = (
                        str(ma_thoat) if ma_thoat is not None
                        else str(trang_thai)
                    )
                    set_cmd_row(
                        payload.get("may", "?"),
                        exit_text,
                        payload.get("dau_ra", "")
                    )

                elif ev_type == "CMD_DONE":

                    run_button.configure(state="normal")
                    if payload.get("loi"):
                        cmd_status_var.set(f"Loi: {payload['loi']}")
                    else:
                        cmd_status_var.set(
                            f"Xong '{payload.get('ma_lenh')}' "
                            f"tren {payload.get('so_may', 0)} may."
                        )

                # (Hau) SU KIEN GUI TEP
                elif ev_type in ("FILE_ACK", "FILE_STATUS", "AGENT_ERR"):

                    file_tab.on_event(ev_type, payload)

                # --------------------------------------
                # DA GUI THONG BAO / CHAT
                # --------------------------------------

                elif ev_type == "NOTICE_SENT":

                    is_notice = payload.get("loai") == "notice"

                    dest = ", ".join(payload.get("sent", [])) or "(khong may nao)"

                    append_log(
                        f"[{payload.get('time', '')}] "
                        f"{'THONG BAO' if is_notice else 'CHAT'} -> {dest}: "
                        f"{payload.get('noi_dung', '')}",
                        "notice" if is_notice else "chat"
                    )

                    if payload.get("skipped"):
                        append_log(
                            "    Bo qua (khong online): "
                            + ", ".join(payload["skipped"]),
                            "sys"
                        )

                    if payload.get("failed"):
                        append_log(
                            "    Gui loi: "
                            + ", ".join(payload["failed"]),
                            "sys"
                        )

                elif ev_type == "FOCUS_ALERT":
                    alert_msg = payload.get("msg", "Có máy vừa ngắt kết nối lúc đang khóa!")
                    append_log(f"[CẢNH BÁO] {alert_msg}", "sys")
                    messagebox.showwarning("Cảnh báo phòng máy", alert_msg)

        except queue.Empty:
            pass

        if not stop_event.is_set():
            root.after(
                50,
                poll_queue
            )

    # ==================================================
    # DONG UNG DUNG
    # ==================================================

    def on_close():

        stop_event.set()
        root.destroy()

    root.protocol(
        "WM_DELETE_WINDOW",
        on_close
    )

    # Cap nhat thong ke ban dau
    update_statistics()

    # Bat dau nhan su kien
    root.after(
        50,
        poll_queue
    )

    root.mainloop()