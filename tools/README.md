# tools/ - công cụ của dự án (chia theo mục đích)

| Thư mục | Nội dung | Lệnh thường dùng |
|---|---|---|
| `quality/` | Kiểm tra chống hồi quy: `regression.py` (+ `regression/*.json` là baseline), `selfcheck.py`, `menu_snapshot.py` | `python tools/quality/regression.py` · `selfcheck.py` · `menu_snapshot.py` (thêm `--record` CHỈ khi cố ý đổi hành vi) |
| `release/` | Phát hành: `release.py` (kiểm tra + commit + tag + push + chờ CI), `build_patch.py` (CI gọi), `publish_patch.py` | `python tools/release/release.py X.Y.Z --notes "..." --files ...` (thêm `--execute` để thực hiện) |
| `jev_router/` | Quy trình AI: Jev phân loại việc, chọn file/hàm, chấm diff (`router.py`, `rules.json`) | `python tools/jev_router/router.py route "<yêu cầu>"` · `gate ... --run-checks` |
| `diagnostics/` | Chẩn đoán/đo đạc trên media thật: `clips_report`, `debug_*`, `diagnose_srt`, `eval_*` | chạy tay khi cần |
| `legacy/` | Workflow patch AI cũ (`apply_patch.py`, `patch.json`, `patch_payloads/`), không dùng trong quy trình hiện tại | - |

Mọi script tự tính gốc dự án (3 cấp lên từ tệp), nên chạy từ thư mục gốc repo. Workflow CI `.github/workflows/release-patch.yml` gọi `tools/release/build_patch.py`.
