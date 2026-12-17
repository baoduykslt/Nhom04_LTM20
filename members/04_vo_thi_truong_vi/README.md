# Thành viên 4: Võ Thị Trường Vi
**Chức năng phụ trách trọn vẹn:** Thông báo tức thì (`NOTICE`) & Kênh chat hai chiều (`REPLY` + phòng chat kế thừa BT7).

## 1. Hiện trạng đã có trong khung sườn
- `chat_logic.py`: đã kế thừa toàn bộ logic `LOGIN`, `MSG`, `WHO`, `PING`, `QUIT` từ `udp_chat_server.py` (Bài tập 7).
- `manager_server.py`: đã tích hợp `ChatRoomState`, nhận `REPLY` và đẩy sự kiện `CHAT_LOG` / `AGENT_REPLY` vào `ui_queue`.
- `manager_ui.py`: có sẵn Tab **Thông báo & Chat** với khung log.
- `agent_app.py`: có nhánh nhận `cmd == "NOTICE"`.

## 2. Những phần cần hoàn thiện tiếp theo
- [x] **Bên Server (`manager_server.py`):**
  - Viết hàm gửi `NOTICE|{noi_dung, tu}` tới một máy, nhóm máy được chọn, hoặc toàn bộ máy đang `online`.
  - Xử lý `REPLY|{noi_dung}` từ tác tử gửi lên: gắn tên máy gửi (`agent_name`) và đẩy vào khung chat của Manager.
- [x] **Bên Giao diện Manager (`manager_ui.py` - Tab Thông báo & Chat):**
  - Danh sách chọn máy đích (hoặc chọn `Tất cả`), ô nhập nội dung thông báo/tin nhắn, nút **Gửi thông báo (`NOTICE`)** và nút **Gửi chat**.
  - Hiển thị rõ lịch sử chat 2 chiều và thông báo đã gửi.
- [x] **Bên Giao diện Agent (`agent_app.py`):**
  - Khi không chạy `--headless`, bật một cửa sổ `tkinter` nhỏ (hoặc chạy ở luồng chính giống `gui_chat_client.py` Bài tập 7, nhận sự kiện từ luồng mạng qua `Queue + root.after()`).
  - Khi nhận `NOTICE`: hiện hộp thoại/cửa sổ thông báo rõ ràng cho sinh viên và có ô nhập + nút **Trả lời (`REPLY`)** gửi lại giảng viên.
  - Đóng cửa sổ thì thoát gọn (gửi `QUIT` hoặc đóng kết nối sạch sẽ).
- [x] **Viết ≥ 3 ca kiểm thử tự động** (`NOTICE` tới nhiều máy, `REPLY` từ Agent tới Manager, chat BT7 `LOGIN/MSG/WHO`) để ghép vào `test_ltm20.py`.

## 3. Phần đã hoàn thiện (sửa trực tiếp trong file gốc)
| File | Nội dung đã làm |
| :--- | :--- |
| `manager_server.py` | `send_notice()` gửi `NOTICE` tới 1 máy / nhóm máy / `all` (chỉ máy online, máy offline được báo lại); `handle_reply()` kiểm tra JSON, rỗng, >1000 byte rồi đẩy `AGENT_REPLY` (kèm tên máy) lên UI; `run_server_async(..., bridge)` + `send_cb` để giao diện gọi sang asyncio |
| `manager_ui.py` | Tab **Thông báo & Chat**: chọn máy / "Tất cả máy đang chạy", ô nhập, nút **Gửi thông báo (NOTICE)**, **Gửi chat**, lịch sử hai chiều có màu |
| `agent_app.py` | Nhận `NOTICE` → cửa sổ tkinter + hộp thoại có ô nhập và nút **Trả lời (REPLY)** (Queue + `root.after()`); đóng cửa sổ thì gửi `QUIT` và đóng kết nối; `--headless` chỉ ghi log |
| `test_ltm20.py` | Thêm 7 ca: `TestNoticeReply` (6 ca) và `TestNoticeAgentSide` (1 ca) |

Giao thức: `NOTICE|{"noi_dung","tu","loai":"notice"|"chat"}` (Server → Agent), `REPLY|{"noi_dung"}` (Agent → Server).

## 4. Lệnh chạy thử
```bash
# Terminal 1 (server + giao diện)
python manager_server.py --port 9004
# Terminal 2, 3 (Agent có cửa sổ)
python agent_app.py --host 127.0.0.1 --port 9004 --name M01
python agent_app.py --find --port 9004 --name M02
# Agent chạy nền, không GUI
python agent_app.py --host 127.0.0.1 --port 9004 --name M03 --headless
# Kiểm thử
python test_ltm20.py
```
