
# manager_ui.py
# Nhom 04 - Lap trinh mang - HK1 2026-2027

import csv
import json
import os
import queue
import threading
import tkinter as tk

from tkinter import ttk, filedialog, messagebox
from datetime import datetime

from protocol import validate_text


def start_manager_ui(
    ui_queue: queue.Queue,
    stop_event: threading.Event,
    send_cb=None
):
    root = tk.Tk()
    root.title("LTM20 - Quan ly phong may (Nhom 04)")
    root.geometry("1050x720")
    root.minsize(850, 600)

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=8, pady=8)

    # ==================================================
    # TAB 1: SO DO PHONG MAY
    # ==================================================

    tab_room = ttk.Frame(notebook)
    notebook.add(tab_room, text="So do phong may")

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
        text="May online: 0",
        font=("Arial", 12, "bold")
    )
    online_label.pack(side="left", padx=10)

    total_label = ttk.Label(
        stats_frame,
        text="Tong so may: 0",
        font=("Arial", 12, "bold")
    )
    total_label.pack(side="left", padx=10)

    # Nut xuat CSV
    export_button = ttk.Button(
        stats_frame,
        text="Xuat danh sach CSV"
    )
    export_button.pack(side="right", padx=10)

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
            text=f"May online: {online_count}"
        )

        total_label.configure(
            text=f"Tong so may: {total_count}"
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
        text="Thong bao & Chat"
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
        text="Chay lenh tu xa"
    )

    ttk.Label(
        tab_cmd,
        text=(
            "TODO (Hung): Danh sach ma lenh whitelist, "
            "nut chay song song & bang ket qua."
        )
    ).pack(pady=20)

    # ==================================================
    # TAB 4: GUI TEP
    # ==================================================

    tab_file = ttk.Frame(notebook)

    notebook.add(
        tab_file,
        text="Gui tep"
    )

    ttk.Label(
        tab_file,
        text=(
            "TODO (Hau): Chon tep nho, gui khung !I, "
            "kiem tra SHA-256 & tien do."
        )
    ).pack(pady=20)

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
                            label = "Dang chay"
                        else:
                            color = "#D3D3D3"
                            label = "Mat lien lac"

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
