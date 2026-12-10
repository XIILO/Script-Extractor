# Jev Router & Gate (`tools/jev_router`)

Trạm điều phối & gác cổng dùng **Jev** (TypeSafe AI `System One` — `Choice` / `Noul`) tách biệt hoàn toàn khỏi app chính (`RUNTIME_ABI = 1`).

## 1. Cài đặt SDK & API key
```powershell
.\.venv\Scripts\pip.exe install typesafe-sdk
```
Đặt biến môi trường (hoặc tạo tệp `tools/jev_router/.env.jev` (cạnh `router.py`) — không commit lên Git):
```env
JEV_API_KEY=your_api_key_here
# Nếu dùng qua OpenRouter:
# JEV_BASE_URL=https://openrouter.ai/api
# JEV_MODEL=jev-latest
```

## 2. Sử dụng hằng ngày
1. **Định tuyến yêu cầu trước khi sửa code** (đọc `ARCHITECTURE.md` → chọn loại tác vụ `crud/bugfix/optimize/ui`, đúng 1–3 nhóm file & bộ quy tắc):
   ```powershell
   .\.venv\Scripts\python.exe tools\jev_router\router.py route "Sửa lỗi sóng âm khi kéo clip"
   ```
   *(Thử nghiệm không cần key: thêm `--dry-run`)*

2. **Kiểm duyệt `git diff` sau khi sửa xong**:
   ```powershell
   .\.venv\Scripts\python.exe tools\jev_router\router.py gate "Sửa lỗi sóng âm khi kéo clip" --task bugfix --run-checks
   ```
