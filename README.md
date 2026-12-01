# GPM TikTok Shop Auto Uploader Pro (v2.0)

Bộ công cụ Desktop / Web Dashboard độc lập kết hợp **MCP Server cho AI**, tự động hóa trọn gói quy trình **Thêm sản phẩm vào Trang trưng bày TikTok Shop** + **Tải video gắn giỏ hàng lên TikTok Studio** + **Hẹn giờ / Lưu nháp / Chống nhận diện Bot** thông qua trình duyệt Antidetect **GPM Login**.

---

## ✨ Tính năng nổi bật

- **Tự động tách ID sản phẩm & Thêm trước vào Trang trưng bày (Showcase):**
  - Tự tách `ID_san_pham` từ tên file video (ví dụ `1732913216234489255_nv1_v1.mp4` -> `https://shop.tiktok.com/vn/pdp/1732913216234489255`).
  - Lọc trùng mã sản phẩm thông minh và kiểm tra trạng thái `Đã thêm` trước khi vào trình tải video.
  - Có nhánh dự phòng tự động: nếu khi gắn link phát hiện sản phẩm chưa có trên Trang trưng bày, hệ thống tự chuyển sang tab Showcase thêm bổ sung ngay mà **không làm đứt quãng tiến trình upload video**.
- **Đầy đủ Cài đặt Bài đăng chuẩn TikTok Studio:**
  - **Thời điểm đăng:** `Đăng ngay` / `Lên lịch` (chọn Ngày, Giờ bội số 5 phút, Múi giờ GMT+7, tự cộng lùi khoảng cách phút cho các video tiếp theo & tự sang ngày/tháng mới) / `Lưu bản nháp`.
  - **Quyền riêng tư:** `Mọi người`, `Bạn bè`, `Chỉ mình tôi`.
  - **Tùy chọn nâng cao:** `Nội dung tải lên chất lượng cao (HD)`, `Bình luận`, `Sử dụng lại nội dung`, `Khai báo nội dung bài đăng`, **`Nội dung do AI tạo (AIGC)`**, `Kiểm soát khán giả (18+)`.
- **Quản lý Profile, Proxy & Cookie trực tiếp:**
  - Tạo mới Profile GPM Login, gắn/sửa/xóa Proxy (`http://`, `socks5://`, `ip:port:user:pass`) trực tiếp trên bảng điều khiển.
  - Xuất sao lưu Cookie & Nạp Cookie đăng nhập 1 chạm.
- **Human Behavior Anti-Bot Engine & Setting Time:**
  - Quỹ đạo rê chuột cong Bezier lệch tâm tự nhiên trước khi click.
  - Làm ấm phiên (Warm-up) lướt dạo trang chủ TikTok đầu phiên.
  - Nhịp gõ bàn phím biến thiên tự nhiên ±35% từng ký tự.
- **3 Cơ chế Tích hợp Tự động hóa Mở rộng:**
  1. **MCP Server tích hợp sẵn (`http://127.0.0.1:8765/mcp`):** Kết nối thẳng vào Antigravity / Claude Code / Cursor để ra lệnh đăng & hẹn giờ bằng ngôn ngữ tự nhiên chỉ với 1 lệnh gọi.
  2. **Watch Folder:** Tự động canh thư mục xuất video của tool render và tự upload ngay khi có file `.mp4` mới.
  3. **Webhook REST API (`POST /api/external/enqueue`):** Gọi trực tiếp từ code Python / C# / Node.js của tool làm video bên ngoài (tự động xếp hàng đợi Queue).

---

## 📁 Cấu trúc thư mục

```text
TikTokAutoUploader/
├── Start_App.bat              # Nhấp đúp để mở ứng dụng Desktop / Web UI
├── Install_Dependencies.bat   # Cài đặt tự động các thư viện cần thiết cho máy mới
├── run_app.py                 # Trình khởi chạy Desktop Window (pywebview) / Browser
├── server.py                  # Backend FastAPI + MCP Server (/mcp) + Webhook API
├── gpm_client.py              # Kết nối GPM Login MCP (Profile, Proxy, Remote Debug Port)
├── tiktok_engine.py           # Lõi tự động hóa Playwright CDP + Showcase + Anti-Bot
├── requirements.txt           # Danh sách thư viện Python
├── settings.example.json      # Mẫu cấu hình hệ thống
├── static/                    # Giao diện Dashboard hiện đại (HTML/CSS/JS)
└── gpm_workflow/              # Tặng kèm project kịch bản gốc (.gscript) cho GPM Automate V3
```

---

## 🚀 Hướng dẫn Cài đặt & Sử dụng nhanh

### Bước 1: Yêu cầu môi trường
- **Python 3.10+** đã cài trên Windows (tick *Add Python to PATH*).
- Phần mềm **GPM Login** đang mở và bật **MCP Server** (mặc định `http://127.0.0.1:9495/mcp`).

### Bước 2: Cài đặt thư viện (chỉ cần chạy 1 lần đầu)
Nhấp đúp vào file **`Install_Dependencies.bat`** (hoặc chạy lệnh):
```bash
pip install -r requirements.txt
```

### Bước 3: Khởi động phần mềm
Nhấp đúp vào file **`Start_App.bat`** (hoặc chạy `python run_app.py`).
- Giao diện phần mềm sẽ tự mở lên (đồng thời truy cập được tại `http://127.0.0.1:8765`).
- Vào tab **👤 Quản lý Profile & Proxy**, dán **Bearer Token** lấy từ mục MCP Server của GPM Login rồi bấm **Lưu & Kết nối lại**.

---

## 🤖 Kết nối MCP cho AI (Antigravity / Claude / Cursor)

Thêm đoạn cấu hình sau vào `mcp_config.json` của trình trợ lý AI (khi `Start_App.bat` đang bật):

```json
{
  "mcpServers": {
    "tiktok-uploader": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

Các MCP tools cung cấp sẵn cho AI:
- `list_tiktok_profiles`
- `scan_video_folder`
- `start_tiktok_upload`
- `get_upload_status`
- `stop_upload_job`
- `set_profile_proxy`

---

## 🔗 Tích hợp với Tool Auto Làm Video bên ngoài (Webhook API)

Gửi `POST http://127.0.0.1:8765/api/external/enqueue` ngay sau khi render xong video:

```python
import requests

requests.post("http://127.0.0.1:8765/api/external/enqueue", json={
    "profile_id": "YOUR_GPM_PROFILE_ID",
    "video_path": r"D:\Videos\1732913216234489255_nv1_v1.mp4",
    "caption_text": "Sản phẩm chất lượng giá siêu hời! #review #tiktokshop ",
    "post_mode": "schedule",
    "schedule_date": "2026-12-02",
    "schedule_time": "20:55",
    "visibility": "Mọi người",
    "high_quality": True,
    "aigc_label": True
})
```

---

## 🔒 Bảo mật
File `.gitignore` đã tự động loại trừ `settings.json` và mọi file `*cookie*.json` để đảm bảo **Bearer Token, Proxy và Cookie tài khoản TikTok của bạn không bao giờ bị đẩy lên GitHub**.
