# Thành viên 2: Phạm Huy Hoàng
**Chức năng phụ trách trọn vẹn:** Sơ đồ phòng máy (JSON + Lưới tkinter) & Xuất báo cáo kiểm kê CSV.

## 1. Hiện trạng đã có trong khung sườn
- `config_room.json`: cấu hình mẫu phòng máy `4 × 5` (từ `M01` đến `M20`).
- `manager_ui.py`: Tab **Sơ đồ phòng máy** đã vẽ sẵn lưới nút theo `config_room.json` và đổi màu Xanh (`#90EE90`) / Xám (`#D3D3D3`) khi nhận sự kiện `AGENT_UPDATE` từ `ui_queue`.

## 2. Những phần cần hoàn thiện tiếp theo
- [ ] **Cửa sổ chi tiết máy khi bấm vào ô lưới:** bấm vào nút `M01` sẽ mở hộp thoại (`Toplevel`) hiển thị đầy đủ thông tin từ `HELLO` & `STATUS` mới nhất: tên máy, người dùng, IP, hệ điều hành, Python, dung lượng đĩa còn trống, thời gian bật (`uptime`), lần cuối thấy.
- [ ] **Xử lý máy lạ (ngoài `config_room.json`):** nếu có máy tên `M99` kết nối vào chưa khai báo tọa độ trong JSON, hiển thị ở danh sách phụ hoặc tự xếp vào hàng cuối để không bị sót máy.
- [ ] **Xuất báo cáo kiểm kê phòng máy ra CSV:** thêm nút **"Xuất kiểm kê CSV"** trên Tab Sơ đồ phòng, xuất các cột: `May, User, IP, OS, Python, DiaTrong_GB, TrangThai, LanCuoiThay` (dùng `csv.writer`, `utf-8-sig` để mở Excel không lỗi font tiếng Việt).
- [ ] **Thanh thống kê nhanh:** hiện số lượng máy `Đang chạy / Tổng số máy` ngay trên đầu Tab Sơ đồ phòng.
- [ ] **Viết ≥ 3 ca kiểm thử tự động** (quá 15s chuyển offline, nhận `STATUS` giữ online, xuất CSV đúng định dạng) để ghép vào `test_ltm20.py`.

## 3. Lệnh chạy test nhanh phần của bạn
```bash
# Terminal 1 (bật cả giao diện):
python manager_server.py --port 9004
# Terminal 2 & 3:
python agent_app.py --host 127.0.0.1 --port 9004 --name M01 --headless
python agent_app.py --host 127.0.0.1 --port 9004 --name M02 --headless
```
