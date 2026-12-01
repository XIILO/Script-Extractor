# Script Extractor Studio

Ứng dụng desktop (PySide6) trích xuất phụ đề/kịch bản từ audio-video bằng **faster-whisper + CTranslate2 trên GPU NVIDIA**, kèm extension cho Adobe Premiere Pro.

Ba khu vực chính:

- **Tạo Script & Phụ Đề**: transcribe hàng loạt, hiệu đính kịch bản, xuất `srt` / `vtt` / `txt` / `json`.
- **Trạm Âm Thanh**: SFX, chuẩn hoá năng lượng âm thanh, cắt khoảng lặng.
- **Dựng Phim Tự Động**: lắp ráp nền, nhạc, sticker theo kịch bản và xuất XML timeline cho Premiere.

## Yêu cầu

| Thành phần | Phiên bản |
|---|---|
| Hệ điều hành | Windows 10/11 x64 |
| Python | **3.11** (bắt buộc: `numpy==1.26.4` không có wheel cho 3.12+) |
| GPU | NVIDIA, driver hỗ trợ CUDA 12. Không có GPU thì tự chạy CPU (`int8`) |
| Premiere Pro | Tuỳ chọn, chỉ cần khi dùng extension |

Không cần cài CUDA Toolkit: cuBLAS đến từ gói `nvidia-cublas-cu12`, cuDNN được đóng kèm trong wheel `ctranslate2`.

## Cài đặt

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Cần build bản `.exe` thì cài thêm công cụ dev:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### Model Whisper

Model không nằm trong repo (vài GB). Đặt model định dạng CTranslate2 vào `models/ctranslate2/`, mỗi model một thư mục chứa `model.bin`:

```
models/ctranslate2/
└── Whisper_v3/
    ├── small/             # openai/whisper-small (bản CTranslate2)
    └── large-turbo-v3/    # deepdml/faster-whisper-large-v3-turbo-ct2
```

App tự quét thư mục này và hiển thị model theo dạng `CTranslate2 - <nhóm> - <tên>`.

## Chạy

```powershell
.venv\Scripts\python.exe main.py
```

Khi chạy, app mở Local API tại `http://127.0.0.1:8765` cho extension Premiere gọi vào (`/api/health`, `/api/transcribe`, `/api/timeline-waveform`).

## Build bản phát hành

```powershell
.venv\Scripts\python.exe build_pipeline.py
```

Pipeline gồm: dọn `build/` + `dist/` → PyInstaller theo `STT_App.spec` → copy tài nguyên → cắt bỏ thư viện thừa → báo cáo dung lượng. Kết quả nằm ở `dist/Script Extractor/Script Extractor.exe`.

## Extension Premiere Pro

Cài từ menu trong app. Installer sẽ:

1. Sinh `Premire_Extention/env.js` và `backend_config.json` theo đường dẫn Python/project của máy hiện tại (hai file này nằm trong `.gitignore`).
2. Bật `PlayerDebugMode` trong registry cho các bản CSXS, để Premiere nạp được extension chưa ký.
3. Copy extension vào `%APPDATA%\Adobe\CEP\extensions\`.

Tài liệu API ExtendScript của Premiere tham khảo trong `docs/`.

## Cấu trúc thư mục

```
main.py                  Điểm vào: thiết lập DLL/CUDA, khởi động Qt
src/
  core/                  Kiểu dữ liệu, cấu hình, logger, event bus, task manager
  engines/               WhisperEngine (faster-whisper), ModelManager
  audio/                 Giải mã PCM (PyAV), waveform, phát media, render timeline
  processors/            Chia câu (chunk), căn thời gian, lọc ảo giác, format phụ đề
  services/              Pipeline phụ đề, Local API, asset, auto-edit, cài extension
  ui/                    Main window, panels, components, viewmodels
config/                  system_settings.json, presets, cấu hình AI chat
profiles/                Profile dựng phim tự động
templates/               Template XML timeline Premiere
Premire_Extention/       Extension CEP cho Premiere Pro
tools/                   Script debug/chẩn đoán, CLI cài extension Premiere
build_pipeline.py        Build + tối ưu dung lượng bản .exe
export_requirements.py   Sinh lại requirements.txt từ import thực tế + phiên bản trong .venv
```

`logs/`, `input/`, `output/`, `models/` và nội dung `assets/` là dữ liệu cục bộ, không đưa lên git.

`_backup/legacy_ai_patch_workflow/` (cũng không đưa lên git) lưu workflow sửa code bằng AI cũ: `ctx.py` gom bối cảnh → AI trả `patch.json` → `tools/apply_patch.py` áp bản vá. Workflow này đã thay bằng AI agent làm việc trực tiếp trên repo, hướng dẫn cho agent nằm ở `CLAUDE.md`.

## Cập nhật dependency

Sau khi nâng cấp gói trong `.venv`:

```powershell
.venv\Scripts\python.exe export_requirements.py
```

Script quét import trong code và ghi lại `requirements.txt` với phiên bản đang cài. Công cụ build (PyInstaller) được giữ riêng ở `requirements-dev.txt`.

> `config/ai_chat_api.json` có trường `api_key`. Đừng commit file này khi đã điền key thật.
