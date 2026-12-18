# Nhóm 04 – Đồ án Lập trình mạng (HK1 2026–2027)
**Đề tài LTM20:** Quản lý phòng máy – Tác tử báo trạng thái, thông báo và lệnh từ xa  
**Mã nhóm / Cổng chính:** `9004` (TCP) | **Cổng tìm server (LAN):** `8004` (UDP)  
**Môi trường yêu cầu:** Python `>= 3.12` (chỉ dùng thư viện chuẩn, không dùng thư viện ngoài cho phần bắt buộc).

---

## 1. Hướng dẫn chạy từng chương trình

Mở Terminal / PowerShell tại thư mục `Nhom4_LTM20/`:

### 1.1. Chạy Máy quản lý (Server + Giao diện `tkinter`)
```bash
python manager_server.py --host 0.0.0.0 --port 9004
```
*(Chạy không giao diện để phục vụ kiểm thử tự động: `python manager_server.py --host 127.0.0.1 --port 9004 --nogui`)*

### 1.2. Chạy Tác tử trên máy sinh viên (Agent)
- **Chạy có giao diện (hiện thông báo & trả lời giảng viên):**
  ```bash
  python agent_app.py --host 127.0.0.1 --port 9004 --name M01
  ```
- **Tự động tìm Máy quản lý trong mạng LAN qua UDP broadcast (`DISCOVER → HERE`):**
  ```bash
  python agent_app.py --find --port 9004 --name M02
  ```
  *(Khi chạy trên 2 máy thật khác nhau trong LAN, chỉ cần dùng `--find` hoặc truyền `--host <IP_máy_quản_lý>`.)*
- **Chạy nền không cần cửa sổ (`--headless`) hoặc tự kiểm tra mạng (`--selftest`):**
  ```bash
  python agent_app.py --host 127.0.0.1 --port 9004 --name M03 --headless
  python agent_app.py --host 127.0.0.1 --port 9004 --name M_TEST --selftest
  ```

### 1.3. Chạy Bộ kiểm thử tự động (44 ca tổng cộng)
*(Mở sẵn `manager_server.py --port 9004` hoặc `--nogui` trước khi chạy)*
```bash
python test_ltm20.py --host 127.0.0.1 --port 9004
python members/01_duong_bao_duy/test_core.py --host 127.0.0.1 --port 9004
```

### 1.4. Chạy Thí nghiệm 200 tác tử giả lập
*(Tắt server đang giữ cổng 9004 trước khi chạy vì script tự khởi tạo server ở tiến trình riêng)*
```bash
python exp_200_agents.py
```

---

## 2. Cấu hình & Tài khoản/Dữ liệu thử
- **`config_room.json`**: Khai báo sơ đồ phòng mẫu `PhongMay_A101` (`4 × 5`, các máy `M01` – `M20`). Các máy có tên khác (vd: `M21`) vẫn kết nối được và hiển thị ở mục *"Máy chưa có trong cấu hình"*.
- **`whitelist.json`**: Danh sách trắng các mã lệnh cho phép tác tử thực thi từ xa (`py_ver`, `ping_server`, `whoami`, `hostname`, `sleep_test`...).
- **Mật khẩu thoát cửa sổ Tác tử (Bảo mật & Mở rộng):** Mặc định là `nhom04` (có thể đổi bằng tham số `--exit-pass`, băm bằng `hashlib.pbkdf2_hmac` với muối ngẫu nhiên).
- **Chế độ "Tập trung lên bảng" (Mở rộng):** Bật/tắt từ Tab *Sơ đồ phòng máy*; nếu Tác tử bị tắt ngang trong lúc đang khóa, Máy quản lý sẽ bật cảnh báo tức thì.
- **Cơ chế chat BT7 (`LOGIN/MSG/WHO`)**: Tương thích trực tiếp với mọi tên hợp lệ (≤ 20 ký tự, không chứa `|` hoặc ký tự điều khiển).

---

## 3. Bảng Chức năng – Tệp – Người phụ trách (Nhóm 04)

| STT | Thành viên | Chức năng phụ trách trọn vẹn | Các tệp phụ trách chính | Đóng góp |
| :-: | :--- | :--- | :--- | :-: |
| 1 | **Dương Bảo Duy** | Lõi kết nối, UDP `DISCOVER/HERE`, `HELLO`, `STATUS` 5s, khóa ghi `write_locks`, `get_local_ip()`, exponential backoff, `Ctrl+C`, `--selftest` | `protocol.py`, `manager_server.py`, `agent_app.py`, `members/01_duong_bao_duy/test_core.py` | 20% |
| 2 | **Phạm Huy Hoàng** | Sơ đồ phòng máy JSON, bảng máy ở server `asyncio`, lưới Xanh/Xám `tkinter`, chi tiết máy, xuất kiểm kê CSV | `config_room.json`, `manager_ui.py` (Tab 1), `test_ltm20.py` | 20% |
| 3 | **Nguyễn Khánh Hưng** | Chạy lệnh từ xa an toàn (`RUN`/`RESULT`, `asyncio.gather` + `timeout`), whitelist `subprocess.run(..., shell=False)`, cắt 4 KB, UI Tab 3 | `remote_cmd.py`, `whitelist.json`, `manager_server.py`, `manager_ui.py` (Tab 3), `test_ltm20.py` | 20% |
| 4 | **Võ Thị Trường Vi** | Thông báo tức thì (`NOTICE`) & Chat 2 chiều (`REPLY`, kế thừa chat BT7), hộp thoại Agent & UI Tab 2 | `chat_logic.py`, `agent_app.py` (GUI), `manager_server.py`, `manager_ui.py` (Tab 2), `test_ltm20.py` | 20% |
| 5 | **Trần Thị Mỹ Hậu** | Truyền tệp nhỏ (`FILE` + `!I` + SHA-256 + chặn `../`), UI Tab 4, tích hợp bộ kiểm thử `test_ltm20.py` & thí nghiệm 200 tác tử | `file_transfer.py`, `agent_file.py`, `file_tab.py`, `test_ltm20.py`, `exp_200_agents.py` | 20% |
