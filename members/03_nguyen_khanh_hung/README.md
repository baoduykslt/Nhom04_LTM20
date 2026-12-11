# Thành viên 3: Nguyễn Khánh Hưng
**Chức năng phụ trách trọn vẹn:** Chạy lệnh từ xa an toàn (`RUN` / `RESULT` song song có hẹn giờ).

## 1. Hiện trạng đã có trong khung sườn
- `whitelist.json`: danh sách mã lệnh mẫu (`py_ver`, `ping_server`, `whoami`, `hostname`).
- `manager_server.py`: có sẵn `self.pending_runs` và nhánh nhận `cmd == "RESULT"`.
- `agent_app.py`: có nhánh nhận `cmd == "RUN"`.
- `manager_ui.py`: có sẵn Tab **Chạy lệnh từ xa**.

## 2. Những phần cần hoàn thiện tiếp theo
- [ ] **Bên Agent (`agent_app.py` / `remote_cmd.py`):**
  - Đọc `whitelist.json` cấu hình sẵn trên máy.
  - Khi nhận `RUN|{ma_lenh, ma_yc, timeout}`: nếu `ma_lenh` **không có** trong whitelist → trả ngay `ERR|6|Mã lệnh không nằm trong danh sách trắng` (tuyệt đối không chạy chuỗi lệnh thô, **không dùng `shell=True`**).
  - Nếu hợp lệ: chạy `subprocess.run(cmd_list, timeout=timeout, capture_output=True, text=True)`, cắt đầu ra (`stdout + stderr`) tối đa **4 KB**, gửi về `RESULT|{ma_yc, ma_thoat, dau_ra}` (dùng `send_lock`). Nếu quá timeout → trả `ERR|7|...` hoặc `RESULT` mã thoát timeout.
- [ ] **Bên Server (`manager_server.py`):**
  - Viết hàm `async run_command_on_agents(targets, ma_lenh, timeout)`: tạo `ma_yc` duy nhất cho từng máy, lưu `asyncio.Future` vào `self.pending_runs`, gửi `RUN` tới các máy được chọn, dùng `asyncio.gather(..., return_exceptions=True)` bọc mỗi máy trong `asyncio.timeout(timeout)`.
  - Khi nhận `RESULT` từ Agent: tìm `Future` tương ứng trong `self.pending_runs` và `set_result(...)`, đồng thời đẩy kết quả về `ui_queue`.
- [ ] **Bên Giao diện (`manager_ui.py` - Tab Chạy lệnh từ xa):**
  - Combobox chọn `ma_lenh` từ danh sách, chọn nhóm máy (hoặc "Tất cả máy đang chạy"), ô nhập `timeout` (giây), nút **Chạy lệnh**.
  - Bảng `ttk.Treeview` hiển thị kết quả từng máy (`Máy`, `Mã thoát`, `Đầu ra / Lỗi`) cập nhật qua `ui_queue` mà không treo giao diện.
- [ ] **Viết ≥ 3 ca kiểm thử tự động** (lệnh hợp lệ, lệnh cấm ngoài whitelist trả `ERR|6`, lệnh treo quá timeout trả `ERR|7` không chặn máy khác) để ghép vào `test_ltm20.py`.
