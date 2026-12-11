# Thành viên 4: Võ Thị Trường Vi
**Chức năng phụ trách trọn vẹn:** Thông báo tức thì (`NOTICE`) & Kênh chat hai chiều (`REPLY` + phòng chat kế thừa BT7).

## 1. Hiện trạng đã có trong khung sườn
- `chat_logic.py`: đã kế thừa toàn bộ logic `LOGIN`, `MSG`, `WHO`, `PING`, `QUIT` từ `udp_chat_server.py` (Bài tập 7).
- `manager_server.py`: đã tích hợp `ChatRoomState`, nhận `REPLY` và đẩy sự kiện `CHAT_LOG` / `AGENT_REPLY` vào `ui_queue`.
- `manager_ui.py`: có sẵn Tab **Thông báo & Chat** với khung log.
- `agent_app.py`: có nhánh nhận `cmd == "NOTICE"`.

## 2. Những phần cần hoàn thiện tiếp theo
- [ ] **Bên Server (`manager_server.py`):**
  - Viết hàm gửi `NOTICE|{noi_dung, tu}` tới một máy, nhóm máy được chọn, hoặc toàn bộ máy đang `online`.
  - Xử lý `REPLY|{noi_dung}` từ tác tử gửi lên: gắn tên máy gửi (`agent_name`) và đẩy vào khung chat của Manager.
- [ ] **Bên Giao diện Manager (`manager_ui.py` - Tab Thông báo & Chat):**
  - Danh sách chọn máy đích (hoặc chọn `Tất cả`), ô nhập nội dung thông báo/tin nhắn, nút **Gửi thông báo (`NOTICE`)** và nút **Gửi chat**.
  - Hiển thị rõ lịch sử chat 2 chiều và thông báo đã gửi.
- [ ] **Bên Giao diện Agent (`agent_app.py`):**
  - Khi không chạy `--headless`, bật một cửa sổ `tkinter` nhỏ (hoặc chạy ở luồng chính giống `gui_chat_client.py` Bài tập 7, nhận sự kiện từ luồng mạng qua `Queue + root.after()`).
  - Khi nhận `NOTICE`: hiện hộp thoại/cửa sổ thông báo rõ ràng cho sinh viên và có ô nhập + nút **Trả lời (`REPLY`)** gửi lại giảng viên.
  - Đóng cửa sổ thì thoát gọn (gửi `QUIT` hoặc đóng kết nối sạch sẽ).
- [ ] **Viết ≥ 3 ca kiểm thử tự động** (`NOTICE` tới nhiều máy, `REPLY` từ Agent tới Manager, chat BT7 `LOGIN/MSG/WHO`) để ghép vào `test_ltm20.py`.
