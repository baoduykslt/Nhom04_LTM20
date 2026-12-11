# Thành viên 5: Trần Thị Mỹ Hậu
**Chức năng phụ trách trọn vẹn:** Truyền tệp nhỏ (`FILE` + khung `!I` + SHA-256) & Tích hợp Bộ kiểm thử (`test_ltm20.py`) + Thí nghiệm 200 tác tử (`exp_200_agents.py`).

## 1. Hiện trạng đã có trong khung sườn
- `protocol.py`: đã chuẩn bị sẵn các hàm đóng/mở khung nhị phân 4 byte `!I`: `pack_bytes_frame`, `send_bytes_frame_sync`, `recv_bytes_frame_sync`, `recv_bytes_frame_async`, và `MAX_FILE_SIZE = 10 MB`.
- `manager_server.py`: có nhánh nhận `FILE_ACK`.
- `agent_app.py`: có nhánh nhận `cmd == "FILE"`.
- `manager_ui.py`: có sẵn Tab **Gửi tệp**.

## 2. Những phần cần hoàn thiện tiếp theo
- [ ] **Chức năng Gửi tệp nhỏ (`FILE` / `FILE_ACK`):**
  - **Bên Manager (`manager_server.py` + `manager_ui.py` Tab Gửi tệp):** chọn tệp từ máy giảng viên, tính `sha256` (`hashlib.sha256`), gửi dòng `FILE|{ten, kich_thuoc, sha256}` rồi gửi ngay khung nhị phân `pack_bytes_frame(data)` (nhớ dùng `asyncio.Lock` cho mỗi writer để không bị `NOTICE`/`RUN` xen vào giữa!). Hiển thị trạng thái nhận `FILE_ACK` của từng máy trên UI.
  - **Bên Agent (`agent_app.py`):** ngay khi nhận dòng `FILE|{...}`, đọc khung `!I` tiếp theo từ socket (dùng `recv_bytes_frame_sync` với phần byte dư trong `buf` nếu có!). Làm sạch tên tệp bằng `os.path.basename()`, chặn `../` và ký tự điều khiển; kiểm tra đủ kích thước và khớp `sha256` mới ghi ra thư mục `received_files/` (qua tệp tạm `.part` rồi `os.replace()`). Khớp thì gửi `FILE_ACK|{ten, trang_thai: "OK"}`, sai thì gửi `ERR|8|...`.
- [ ] **Bộ kiểm thử tự động (`test_ltm20.py`):**
  - Chạy bằng 1 lệnh (`python test_ltm20.py --host 127.0.0.1 --port 9004`), tự in `Đạt` / `SAI`.
  - Gom ít nhất **15 ca** (bao gồm 3 ca của phần `FILE`: tệp hợp lệ đúng SHA-256, tệp tên chứa `../`, tệp sai SHA-256/vượt giới hạn; cộng thêm các ca từ Duy, Hoàng, Hưng, Vi).
- [ ] **Chương trình thí nghiệm bắt buộc (`exp_200_agents.py`):**
  - Giả lập **200 tác tử** trong 1 tiến trình `asyncio` kết nối vào `manager_server.py`.
  - Đo và in bảng số liệu: (1) Bộ nhớ (RAM) của máy quản lý khi 200 tác tử giữ kết nối & gửi `STATUS`; (2) Độ trễ phát hiện máy chết khi ngắt đột ngột một nhóm tác tử; (3) Thời gian gửi `RUN` và gom đủ 200 `RESULT`.
