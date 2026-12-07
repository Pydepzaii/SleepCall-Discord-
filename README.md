# SleepCall

Bot Discord chạy trên Windows giúp theo dõi trạng thái voice call của bạn và **tự động tắt máy tính** khi bạn thoát hẳn khỏi voice channel (hoặc theo lịch hẹn giờ `/sleeptime`).

---

## Tính năng chính

- **Tự động tắt máy khi thoát voice call**: Khi tài khoản được theo dõi (`TARGET_USER_ID`) thoát hẳn khỏi voice channel, bot sẽ đếm ngược `SHUTDOWN_DELAY_SECONDS` (mặc định `5` giây) rồi chạy lệnh tắt máy Windows (`shutdown /s /f /t 0`).
  - Nếu bạn **vào lại voice** trong thời gian đếm ngược, bot sẽ tự động hủy tắt máy.
  - Nếu bạn chỉ **chuyển sang voice channel khác**, bot sẽ không tắt máy.
- **Slash Commands** (chỉ `TARGET_USER_ID` mới có quyền sử dụng, phản hồi riêng tư `ephemeral`):
  - `/status`: Xem trạng thái đếm ngược, hẹn giờ `/sleeptime`, chế độ `/friendkick` và chế độ vận hành (`DRY-RUN` / `LIVE`).
  - `/sleeptime <seconds>`: Hẹn giờ (tối thiểu `1` giây) để bot kick bạn (và bạn bè nếu bật `/friendkick`) khỏi voice rồi tắt máy.
  - `/friendkick <enabled>`: Bật hoặc tắt chế độ kick kèm danh sách `FRIEND_USER_IDS` trong `.env`.
  - `/cancel`: Hủy đếm ngược tắt máy hoặc hẹn giờ `/sleeptime` đang chạy.
- **Chế độ Dry-run an toàn**: Cho phép chạy thử nghiệm để kiểm tra log và lệnh mà không kick hay tắt máy thật.

---

## Công nghệ sử dụng

- **Ngôn ngữ**: Python 3.10+ (khuyến nghị Python 3.13)
- **Thư viện Discord**: [`py-cord`](https://pycord.dev/) (`py-cord` — cung cấp `discord.Bot`, `@bot.slash_command`, `discord.Option`)
  > **Lưu ý**: Dự án sử dụng **`py-cord`**, không dùng `discord.py`. Không cài đồng thời cả hai thư viện trong cùng một môi trường ảo vì đều dùng chung namespace `import discord`.
- **Thư viện chuẩn Python**: `asyncio`, `argparse`, `dataclasses`, `logging`, `os`, `pathlib`, `subprocess`, `unittest` (file `.env` được đọc trực tiếp bởi `config.py`, không cần cài thêm `python-dotenv`).
- **Hệ điều hành**: Windows (`os.name == "nt"`).

---

## Hướng dẫn cài đặt từ A đến Z

### Bước 1: Tạo Bot trên Discord Developer Portal

1. Truy cập [Discord Developer Portal](https://discord.com/developers/applications) và đăng nhập tài khoản Discord của bạn.
2. Nhấn nút **New Application** ở góc trên bên phải, nhập tên ứng dụng (ví dụ: `SleepCall`), đồng ý điều khoản và nhấn **Create**.
3. Ở thanh menu bên trái, chọn **Bot**:
   - Nhấn **Reset Token** -> **Yes, do it!** -> **Copy** để sao chép **Bot Token**.
   - Lưu ý: Token có dạng 3 phần ngăn cách bởi 2 dấu chấm. **Không** lấy nhầm `Client Secret` ở mục OAuth2.
4. (Tùy chọn) Trong mục **Bot**, bạn có thể tắt **Public Bot** nếu chỉ muốn tự mình mời bot vào server riêng.
   - Bot sử dụng `discord.Intents.default()` (đã bao gồm quyền nhận sự kiện `voice_states` và `guilds`), không bắt buộc bật thêm Privileged Gateway Intents.

---

### Bước 2: Thêm (Add) Bot vào Discord Server

1. Trong Discord Developer Portal, chọn mục **OAuth2** -> **URL Generator** ở thanh menu bên trái.
2. Ở phần **Scopes**, tick chọn cả 2 mục sau:
   - `bot`
   - `applications.commands` *(bắt buộc để sử dụng các lệnh `/status`, `/sleeptime`, `/friendkick`, `/cancel`)*
3. Sau khi tick `bot`, kéo xuống phần **Bot Permissions** và tick chọn:
   - `View Channels`
   - `Move Members` *(bắt buộc để bot có thể kick bạn hoặc bạn bè khỏi voice channel khi dùng `/sleeptime` hoặc `/friendkick`)*
4. Kéo xuống cuối trang, nhấn **Copy** ở ô **Generated URL**.
5. Dán URL đó vào trình duyệt, chọn Server bạn muốn thêm bot (bạn cần có quyền **Manage Server** hoặc **Administrator** trên server đó) và nhấn **Authorize**.

---

### Bước 3: Lấy Discord User ID

1. Mở ứng dụng Discord -> vào **User Settings** (biểu tượng bánh răng ở góc dưới bên trái).
2. Chọn mục **Advanced** -> bật **Developer Mode**.
3. Quay lại server/danh sách chat, **chuột phải vào tên hoặc avatar của bạn** -> chọn **Copy User ID**.
4. (Tùy chọn) Nếu muốn dùng tính năng `/friendkick`, làm tương tự để lấy User ID của bạn bè.

---

### Bước 4: Thiết lập mã nguồn và môi trường Python

1. **Clone repository về máy**:
   ```bash
   git clone <url-repo-cua-ban>
   cd SleepCall
   ```

2. **Tạo và kích hoạt môi trường ảo (`.venv`)**:
   - Trên **PowerShell**:
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - Trên **Command Prompt (CMD)**:
     ```cmd
     python -m venv .venv
     .\.venv\Scripts\activate.bat
     ```

3. **Cài đặt thư viện**:
   ```bash
   pip install py-cord
   ```

4. **Tạo file cấu hình `.env`**:
   - Sao chép từ file mẫu `.env.example`:
     ```powershell
     Copy-Item .env.example .env
     ```
     *(hoặc `copy .env.example .env` trên CMD)*
   - Mở file `.env` và điền thông tin của bạn:
     ```env
     # Token bot từ Discord Developer Portal (mục Bot -> Reset Token)
     DISCORD_BOT_TOKEN=your_bot_token_here

     # Discord User ID của bạn
     TARGET_USER_ID=123456789012345678

     # Thời gian chờ (giây) sau khi thoát call trước khi tắt máy
     SHUTDOWN_DELAY_SECONDS=5

     # Đặt false khi muốn tắt máy thật; true để test an toàn (Dry-run)
     DRY_RUN=true

     # Danh sách Discord User ID bạn bè sẽ bị kick cùng khi bật /friendkick true (ngăn cách bởi dấu phẩy)
     FRIEND_USER_IDS=

     # Trạng thái mặc định của /friendkick khi khởi động bot (true/false)
     FRIEND_KICK=false
     ```

---

### Bước 5: Chạy Bot

- **Chạy theo cấu hình `DRY_RUN` trong `.env`**:
  ```bash
  python main.py
  ```
- **Chạy chế độ test an toàn** (chỉ ghi log, không kick/tắt máy thật — ghi đè `.env`):
  ```bash
  python main.py --dry-run
  ```
- **Chạy chế độ thật** (kick và tắt máy thật — ghi đè `.env`):
  ```bash
  python main.py --live
  ```

Khi bot đăng nhập thành công, terminal sẽ hiển thị log dạng:
```text
Đã đăng nhập với tên: <TenBot> | Theo dõi User ID: <ID> | Chế độ: ...
```

> **Mẹo**: Sau khi bot online lần đầu, nếu chưa thấy các lệnh `/` hiện ra trong Discord, hãy đợi vài chục giây hoặc nhấn `Ctrl + R` để tải lại ứng dụng Discord.

---

## Kiểm thử (Unit Tests)

Chạy bộ kiểm thử có sẵn bằng `unittest`:

```bash
python -m unittest discover -s tests
```

---

## Lưu ý bảo mật khi đưa lên Git

- File `.gitignore` đã được cấu hình để bỏ qua `.env`, `.venv/`, `.idea/`, `__pycache__/`, `*.py[cod]` và `*.log`.
- **Tuyệt đối không** đẩy file `.env` hoặc chia sẻ `DISCORD_BOT_TOKEN` công khai lên GitHub/GitLab. Nếu lỡ để lộ token, hãy vào ngay Discord Developer Portal -> **Bot** -> **Reset Token** để vô hiệu hóa token cũ.
