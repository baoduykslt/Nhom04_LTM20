# Nhóm 04 – Đồ án Lập trình mạng (HK1 2026–2027)
**Đề tài LTM20:** Quản lý phòng máy – Tác tử báo trạng thái, thông báo và lệnh từ xa  
**Mã nhóm / Cổng chính:** `9004` (TCP) | **Cổng tìm server (LAN):** `8004` (UDP)  
**Yêu cầu môi trường:** Python `>= 3.12` (chỉ dùng thư viện chuẩn cho phần bắt buộc).

---

## 1. Cấu trúc thư mục dự án

```text
Nhom4_LTM20/
├── .gitignore
├── README.md                  # Tài liệu hướng dẫn chung & bảng phân công
├── protocol.py                # Giao thức dùng chung (kế thừa BT7 + khung JSON & !I)
├── chat_logic.py              # Logic phòng chat thuần (kế thừa từ udp_chat_server.py BT7)
├── config_room.json           # Cấu hình sơ đồ phòng máy (hàng x cột)
├── whitelist.json             # Danh sách trắng mã lệnh an toàn cho Tác tử
├── manager_server.py          # Khung Server asyncio (TCP 9004 + UDP 8004)
├── manager_ui.py              # Khung giao diện Quản lý (tkinter)
├── agent_app.py               # Khung Tác tử máy sinh viên (TCP + UDP + --headless)
└── members/                   # Không gian làm việc & hướng dẫn chi tiết từng thành viên
    ├── 01_duong_bao_duy/
    ├── 02_pham_huy_hoang/
    ├── 03_nguyen_khanh_hung/
    ├── 04_vo_thi_truong_vi/
    └── 05_tran_thi_my_hau/
```

---

## 2. Lệnh chạy khung sườn hiện tại

Mở 2 terminal trong thư mục `Nhom4_LTM20/`:

1. **Chạy Máy quản lý (Server + Giao diện):**
   ```bash
   python manager_server.py --host 0.0.0.0 --port 9004
   ```
   *(Hoặc chạy không giao diện để test server: `python manager_server.py --port 9004 --nogui`)*

2. **Chạy Tác tử giả lập (không cần GUI để test nhiều máy):**
   ```bash
   python agent_app.py --host 127.0.0.1 --port 9004 --name M01 --headless
   ```
   *(Hoặc tự tìm server qua UDP broadcast trong LAN: `python agent_app.py --find --port 9004 --name M01 --headless`)*

---

## 3. Bảng phân công chức năng trọn vẹn (5 thành viên)

| STT | Thành viên | Chức năng phụ trách trọn vẹn | Thư mục hướng dẫn | Đóng góp |
| :-: | :--- | :--- | :--- | :-: |
| 1 | **Dương Bảo Duy** | Lõi kết nối, UDP `DISCOVER/HERE`, `HELLO`, `STATUS` 5s, phát hiện mất >15s, exponential backoff, Ctrl+C | [01_duong_bao_duy](members/01_duong_bao_duy/README.md) | 20% |
| 2 | **Phạm Huy Hoàng** | Sơ đồ phòng JSON, bảng máy `asyncio`, lưới xanh/xám `tkinter`, chi tiết máy, xuất CSV | [02_pham_huy_hoang](members/02_pham_huy_hoang/README.md) | 20% |
| 3 | **Nguyễn Khánh Hưng** | Chạy lệnh từ xa `RUN`/`RESULT` (`asyncio.gather` + `timeout`), whitelist `subprocess.run`, cắt 4 KB, UI lệnh | [03_nguyen_khanh_hung](members/03_nguyen_khanh_hung/README.md) | 20% |
| 4 | **Võ Thị Trường Vi** | Thông báo `NOTICE` & Chat 2 chiều `REPLY` (kế thừa BT7), hộp thoại Agent & tab Chat/Notice Manager | [04_vo_thi_truong_vi](members/04_vo_thi_truong_vi/README.md) | 20% |
| 5 | **Trần Thị Mỹ Hậu** | Truyền tệp nhỏ `FILE` (`!I` + SHA-256 + chặn `../`), tích hợp `test_ltm20.py` (≥15 ca) & `exp_200_agents.py` | [05_tran_thi_my_hau](members/05_tran_thi_my_hau/README.md) | 20% |

---

## 4. Quy ước làm việc nhóm trên GitHub
- Không push trực tiếp code đang dở lên nhánh `main`. Mỗi thành viên tạo nhánh riêng: `feat/<ten-viet-tat>-<chuc-nang>` (ví dụ: `feat/duy-core`, `feat/hoang-room`, `feat/hung-cmd`, `feat/vi-notice`, `feat/hau-file`).
- Mỗi thành viên viết **ít nhất 3 ca kiểm thử tự động** cho phần của mình để gộp vào `test_ltm20.py`.
- Không commit file rác (`__pycache__`, `.venv`, file log/tệp thử lớn).
