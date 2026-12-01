# Hướng dẫn cho AI agent

Script Extractor Studio: app desktop PySide6 trích xuất phụ đề bằng faster-whisper + CTranslate2 (GPU NVIDIA), kèm extension CEP cho Premiere Pro. Tổng quan và cấu trúc thư mục: xem `README.md`.

## Môi trường

- Python **3.11** trong `.venv` (numpy 1.26.4 không chạy trên 3.12+). Luôn gọi `.venv\Scripts\python.exe`, không dùng Python hệ thống.
- Chạy app: `.venv\Scripts\python.exe main.py`.
- Dependency runtime ở `requirements.txt`, công cụ build ở `requirements-dev.txt`. Sau khi đổi gói, chạy `export_requirements.py` để sinh lại `requirements.txt`, không sửa tay rồi để lệch.
- cuBLAS lấy từ `.venv\Lib\site-packages\nvidia\cublas\bin`. `main.py` tự đưa thư mục này vào PATH khi chạy từ source; bản build PyInstaller copy DLL vào `_internal`.
- Comment, log và thông báo UI viết bằng tiếng Việt, giữ đúng giọng văn của code xung quanh.

## Nguyên tắc làm việc

1. **Phản biện trước khi làm.** Yêu cầu không hợp lý hoặc không tối ưu (về thời gian, bộ nhớ, độ phức tạp) thì nói rõ và đề xuất phương án tốt hơn, không làm theo một cách máy móc.
2. **LEAN, DRY, KISS, YAGNI.** Không thêm abstraction, cấu hình hay code dự phòng khi chưa cần. Tái sử dụng code có sẵn trước khi viết mới.
3. **Sửa nhỏ, đúng chỗ.** Ưu tiên sửa theo hàm hoặc thành phần nhỏ; chỉ viết lại cả file khi thật sự cần.
4. **Toàn vẹn thay đổi.** Một thay đổi phải hoàn chỉnh và không làm hỏng logic phụ thuộc. Không để lại placeholder kiểu `# ... giữ nguyên`, `# TODO`, `/* rest of code */`.
5. **Không đoán.** Đọc code thật trước khi dùng tên hàm, tên biến hay giả định về luồng dữ liệu.
6. **Comment giải thích "tại sao".** Chỉ comment ở business logic, workaround hoặc ràng buộc kỹ thuật; ghi nguồn (bug, issue, quyết định thiết kế) khi có. Không comment những đoạn hiển nhiên.

## App chính và extension Premiere

`src/` (app) và `Premire_Extention/` (CEP) phải độc lập ở mức cần thiết; chúng giao tiếp qua Local API (`src/services/api_server.py`, mặc định `127.0.0.1:8765`).

- Không sửa phía bên kia chỉ để đáp ứng nhanh một yêu cầu. Nếu yêu cầu buộc phải đổi extension hoặc đổi hợp đồng API, **mô tả trước những gì sẽ thay đổi ở mỗi phía và chờ người dùng xác nhận**.
- Tài liệu API ExtendScript của Premiere nằm trong `docs/`; tra ở đó để đánh giá tính khả thi trước khi đề xuất.
- `Premire_Extention/env.js` và `backend_config.json` do `PremiereInstaller` sinh theo từng máy: không sửa tay, không commit.

## Không động vào

- `_backup/`: bản lưu workflow patch AI cũ (`ctx.py`, `apply_patch.py`, `Systemprompt.txt`). Chỉ để tham khảo.
- `models/`, `assets/`, `logs/`, `input/`, `output/`: dữ liệu cục bộ của người dùng.

## Menu chuột phải

Trước khi thêm/sửa lệnh trong menu chuột phải (timeline, khối phụ đề, clip, track), đọc `docs/MENU_DESIGN.md`.
Tóm tắt: mỗi đối tượng một nhóm lệnh; đối tượng vừa bấm thì nhóm của nó nằm thẳng cấp 1; mục không dùng được
thì hiện mờ kèm lý do (`(chưa đặt I/O)`, `(cần ≥ 2 câu)`, `(trống)`…), không ẩn; một lệnh chỉ có một nhãn và
một hàm điều kiện dùng chung với handler. Kiểm tra bằng `tools\menu_snapshot.py`.

## Git & kiểm tra hồi quy

Repo dùng git; mốc sạch đầu tiên là tag `baseline`. Trước khi sửa một mảng lớn, tạo nhánh (`git switch -c <việc>`), xong thì
`git diff` để tự soát lại. Hook `.githooks/pre-commit` (đã bật bằng `core.hooksPath`) chặn commit file > 5 MB và file
`config/ai_chat_api.json` (dễ chứa API key thật).

Không có test đơn vị cho `src/`. Lưới an toàn duy nhất là snapshot hồi quy:

```powershell
.venv\Scripts\python.exe tools\regression.py            # so sánh với snapshot, exit 1 nếu khác
.venv\Scripts\python.exe tools\regression.py --record   # chỉ chạy khi CỐ Ý đổi hành vi
```

Snapshot nằm ở `tools/regression/chunk_builder.json` (đầu vào cố định, chạy vài giây, không cần model/audio/GPU). Sửa
`chunk_builder`, `acoustic_aligner`, `subtitle_formatter`… thì phải chạy lệnh này trước khi báo xong. Nếu diff là chủ ý,
ghi lý do vào commit message rồi `--record` lại.

Các bất biến thuần (quy tắc "1 clip video" dùng chung giữa menu và handler, ghi cache nguyên tử, khoá/khử trùng) nằm ở:

```powershell
.venv\Scripts\python.exe tools\selfcheck.py            # ~1 giây, phải in "TẤT CẢ OK"
```


