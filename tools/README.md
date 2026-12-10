# tools/ - công cụ của dự án (chia theo mục đích)

| Thư mục | Nội dung | Lệnh thường dùng |
|---|---|---|
| `quality/` | Kiểm tra chống hồi quy: `regression.py` (+ `regression/*.json` là baseline), `selfcheck.py`, `menu_snapshot.py` | `python tools/quality/regression.py` · `selfcheck.py` · `menu_snapshot.py` (thêm `--record` CHỈ khi cố ý đổi hành vi) |
| `build/` | Đóng gói và yêu cầu thư viện: `build_pipeline.py` (PyInstaller + chép tài nguyên), `export_requirements.py` (sinh `requirements.txt`, chỉ quét mã runtime) | `python tools/build/build_pipeline.py` · `python tools/build/export_requirements.py` |
| `release/` | Phát hành: `release.py` (kiểm tra + commit + tag + push + chờ CI), `build_patch.py` (CI gọi), `publish_patch.py` | `python tools/release/release.py X.Y.Z --notes "..." --files ...` (thêm `--execute` để thực hiện) |
| `jev_router/` | Quy trình AI (khóa Jev ở `jev_router/.env.jev`, đã ignore): Jev phân loại việc, chọn file/hàm, chấm diff (`router.py`, `rules.json`) | `python tools/jev_router/router.py route "<yêu cầu>"` · `gate ... --run-checks` |
| `diagnostics/` | Chẩn đoán/đo đạc trên media thật: `clips_report`, `debug_*`, `diagnose_srt`, `eval_*` | chạy tay khi cần |
| `legacy/` | Workflow patch AI cũ (`apply_patch.py`, `patch.json`, `patch_payloads/`), không dùng trong quy trình hiện tại | - |

Mọi script tự tính gốc dự án (3 cấp lên từ tệp), nên chạy từ thư mục gốc repo. Workflow CI `.github/workflows/release-patch.yml` gọi `tools/release/build_patch.py`.

**Ở lại thư mục gốc (công cụ ngoài tìm chúng ở đó):** `main.py`, `cli_main.py` (điểm vào chương trình, `STT_App.spec` trỏ tới), `STT_App.spec` (PyInstaller), `requirements*.txt` (pip/CI), `.gitignore`, `.gitattributes` (git), `CLAUDE.md` (Claude Code), `ctx.py` (một đường dẫn duy nhất cho người và AI; skill, `CLAUDE.md` và `router.py` đều gọi nó).
