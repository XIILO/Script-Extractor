# Hướng dẫn cho AI agent

Script Extractor Studio: app desktop PySide6 trích xuất phụ đề bằng faster-whisper + CTranslate2 (GPU NVIDIA). Cấu trúc thư mục: xem `src/`, `tools/`, `agent-harness/`.

## Môi trường

- Python **3.11** trong `.venv` (numpy 1.26.4 không chạy trên 3.12+). Luôn gọi `.venv\Scripts\python.exe`, không dùng Python hệ thống.
- Chạy app: `.venv\Scripts\python.exe main.py`.
- Dependency runtime ở `requirements.txt`, công cụ build ở `requirements-dev.txt`. Sau khi đổi gói, chạy `tools/build/export_requirements.py` để sinh lại `requirements.txt`, không sửa tay rồi để lệch.
- cuBLAS lấy từ `.venv\Lib\site-packages\nvidia\cublas\bin`. `main.py` tự đưa thư mục này vào PATH khi chạy từ source; bản build PyInstaller copy DLL vào `_internal`.
- Comment, log và thông báo UI viết bằng tiếng Việt, giữ đúng giọng văn của code xung quanh.

## Nguyên tắc làm việc

1. **Phản biện trước khi làm.** Yêu cầu không hợp lý hoặc không tối ưu (về thời gian, bộ nhớ, độ phức tạp) thì nói rõ và đề xuất phương án tốt hơn, không làm theo một cách máy móc.
2. **LEAN, DRY, KISS, YAGNI.** Không thêm abstraction, cấu hình hay code dự phòng khi chưa cần. Tái sử dụng code có sẵn trước khi viết mới.
3. **Sửa nhỏ, đúng chỗ.** Ưu tiên sửa theo hàm hoặc thành phần nhỏ; chỉ viết lại cả file khi thật sự cần.
4. **Toàn vẹn thay đổi.** Một thay đổi phải hoàn chỉnh và không làm hỏng logic phụ thuộc. Không để lại placeholder kiểu `# ... giữ nguyên`, `# TODO`, `/* rest of code */`.
5. **Không đoán.** Đọc code thật trước khi dùng tên hàm, tên biến hay giả định về luồng dữ liệu.
6. **Comment giải thích "tại sao".** Chỉ comment ở business logic, workaround hoặc ràng buộc kỹ thuật; ghi nguồn (bug, issue, quyết định thiết kế) khi có. Không comment những đoạn hiển nhiên.

## Extension Premiere

Mã extension CEP (`Premire_Extention/`) và tài liệu của nó đã gỡ khỏi repo (khôi phục được từ lịch sử git, xem commit dọn dự án cũ). `src/` không còn Local API cho extension; đừng thêm lại khi chưa được yêu cầu.

## Không động vào

- `models/`, `assets/`, `logs/`, `input/`, `output/`: dữ liệu cục bộ của người dùng.

## Quy trình làm việc qua Jev (BẮT BUỘC khi sửa/thêm tính năng)

Dùng skill `jev-script-extractor-dev`; không quét cả repo. Thứ tự:

1. `tools\jev_router\router.py route "<yêu cầu>"` → Jev (qua `ctx.py`) phân loại việc (`crud/bugfix/optimize/ui/media_export/release/tooling`), chọn nhóm thư mục, rồi file, rồi **hàm + dải dòng** cần đọc, kèm checklist, quy ước cứng và lệnh test.
2. Đọc đúng dải dòng bằng lệnh `Doc bang` mà bước 1 in ra (`tools/jev_router/ctx.py --step 2 --pick "file:a-b"`); cần chữ ký thì `tools/jev_router/ctx.py --sig`.
3. Sửa trong phạm vi đó, thêm/cập nhật test.
4. `router.py gate "<yêu cầu>" --task <loại> --run-checks` (gate đọc diff các thay đổi còn sống; chạy compileall + menu_snapshot + regression + selfcheck + pytest nhóm). Gate là tham khảo; kết quả test xác định mới là cổng.
5. Phát hành **chỉ khi người dùng yêu cầu**: `tools\release\release.py X.Y.Z --notes "..." --files ...` (xem skill); không bao giờ xóa/di chuyển tag đã đẩy.

Khóa API Jev nằm ở `tools/jev_router/.env.jev` (đã ignore, bị chặn đọc trong `.claude/settings.json`); không commit.

## Chu kỳ commit (có sửa đổi là commit)

- **Mỗi lần sửa đổi xong** (đã chạy test/kiểm tra liên quan và qua) thì **commit ngay**, trước khi nhận việc kế tiếp. Không để dồn.
- Mỗi commit một nhóm việc, tiêu đề `feat/fix/chore/docs: ...`, kèm dòng `Co-Authored-By` theo hướng dẫn hiện hành. Nếu thay đổi chưa qua kiểm tra thì chưa commit, báo rõ cho người dùng.
- Chỉ `git add` đúng tệp của việc vừa làm; không bao giờ add `config/system_settings.json`, mọi tệp `.env*`, `_AI_Context_Export/`; không gom lẫn thay đổi dang dở của phiên khác (xem `git status` trước khi add).
- Commit khác với đẩy: `git push` chỉ khi người dùng yêu cầu (hoặc cùng bước phát hành bằng `tools/release/release.py`). Trước khi đẩy quét khóa API trong diff.

## Menu chuột phải

Quy ước khi thêm/sửa lệnh trong menu chuột phải (timeline, khối phụ đề, clip, track) (tài liệu `MENU_DESIGN.md` đã gỡ, đây là bản tóm tắt còn lại): mỗi đối tượng một nhóm lệnh; đối tượng vừa bấm thì nhóm của nó nằm thẳng cấp 1; mục không dùng được
thì hiện mờ kèm lý do (`(chưa đặt I/O)`, `(cần ≥ 2 câu)`, `(trống)`…), không ẩn; một lệnh chỉ có một nhãn và
một hàm điều kiện dùng chung với handler. Kiểm tra bằng `tools\quality\menu_snapshot.py`.

## Git & kiểm tra hồi quy

Repo dùng git; mốc sạch đầu tiên là tag `baseline`. Trước khi sửa một mảng lớn, tạo nhánh (`git switch -c <việc>`), xong thì
`git diff` để tự soát lại. Hook `.githooks/pre-commit` (đã bật bằng `core.hooksPath`) chặn commit file > 5 MB và file
`config/ai_chat_api.json` (dễ chứa API key thật).

Có bộ test pytest ở `agent-harness/cli_anything/script_extractor/tests/` (bỏ `test_full_e2e.py` vì 6 ca `TestCLISubprocess` lỗi sẵn từ trước) cùng snapshot hồi quy:

```powershell
.venv\Scripts\python.exe tools\quality\regression.py            # so sánh với snapshot, exit 1 nếu khác
.venv\Scripts\python.exe tools\quality\regression.py --record   # chỉ chạy khi CỐ Ý đổi hành vi
```

Snapshot nằm ở `tools/quality/regression/chunk_builder.json` (đầu vào cố định, chạy vài giây, không cần model/audio/GPU). Sửa
`chunk_builder`, `acoustic_aligner`, `subtitle_formatter`… thì phải chạy lệnh này trước khi báo xong. Nếu diff là chủ ý,
ghi lý do vào commit message rồi `--record` lại.

Các bất biến thuần (quy tắc "1 clip video" dùng chung giữa menu và handler, ghi cache nguyên tử, khoá/khử trùng) nằm ở:

```powershell
.venv\Scripts\python.exe tools\quality\selfcheck.py            # ~1 giây, phải in "TẤT CẢ OK"
```


