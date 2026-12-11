# Thành viên 1: Dương Bảo Duy
**Chức năng phụ trách trọn vẹn:** Lõi kết nối, Phát hiện server (UDP) & Chịu lỗi (Reconnect / Heartbeat).

## 1. Hiện trạng đã có trong khung sườn
- `protocol.py`: các hàm `split_lines`, `encode_cmd`, `parse_cmd`.
- `manager_server.py`: `UdpDiscoveryProtocol` (`DISCOVER|04 → HERE|...|9004`), nhận `HELLO`, `STATUS` và `reap_heartbeat_loop()` quét quá 15s.
- `agent_app.py`: `discover_server()`, gửi `HELLO`, luồng `STATUS` mỗi 5s, vòng lặp kết nối lại theo exponential backoff (`1, 2, 4... tối đa 30s`).

## 2. Những phần cần hoàn thiện tiếp theo
- [ ] **Kiểm tra lại logic UDP Broadcast trên 2 máy thật trong LAN:** đảm bảo nhận đúng IP card mạng LAN (tránh trường hợp máy có nhiều card ảo VMware/VirtualBox gửi sai subnet).
- [ ] **Hoàn thiện dọn phiên & Ctrl+C:** khi nhấn `Ctrl+C` ở `manager_server.py` phải gửi thông báo gọn cho các tác tử/client đang mở trước khi đóng socket; kiểm tra không rò rỉ socket khi client đóng đột ngột.
- [ ] **Xử lý tham số `--selftest` cho giao diện:** bổ sung chế độ `--selftest` kiểm tra phần mạng không cần màn hình (theo yêu cầu chung Mục 3, dòng 6).
- [ ] **Kiểm tra dữ liệu `HELLO` / `STATUS` độc hại:** chặn tên máy quá 20 ký tự, chứa `|`, `\n` hoặc JSON sai kiểu số (`uptime`, `dia_trong`).
- [ ] **Viết ≥ 3 ca kiểm thử tự động** (UDP discovery, reconnect backoff, dữ liệu UTF-8 hỏng / dòng quá 64 KB) để ghép vào `test_ltm20.py`.

## 3. Lệnh chạy test nhanh phần của bạn
```bash
# Terminal 1:
python manager_server.py --port 9004 --nogui
# Terminal 2:
python agent_app.py --find --port 9004 --name M01 --headless
```
Thử tắt Terminal 1 rồi bật lại sau 5 giây để kiểm tra Agent tự kết nối lại.
