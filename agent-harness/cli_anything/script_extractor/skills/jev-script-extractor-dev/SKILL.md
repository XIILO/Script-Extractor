---
name: jev-script-extractor-dev
description: >
  Strict Jev-routed coding workflow for Speech-To-Text-Ctranslate2_GPU (Script Extractor).
  Locks the coding LLM to ONLY the 1–4 files and exact rule set (`crud`, `bugfix`, `optimize`, `ui`, `media_export`, `release`, `tooling`)
  selected by `tools/jev_router/router.py` + `ctx.py`, preventing full-repo scanning and context bloat.
  ALWAYS use this skill when the user invokes `jev-script-extractor-dev`, asks to "dùng jev", "chạy theo skill jev",
  "route bằng jev", or asks to implement a feature, fix a bug, optimize, or update UI in Script Extractor
  under the Jev-guided workflow.
---

# Script Extractor — Jev-Guided Edit (Scope-Locked Workflow)

Mục tiêu: **Khóa chặt phạm vi đọc/sửa của LLM** trong dự án **Script Extractor** bằng [`tools/jev_router/router.py`](file:///D:/Apps/Development/py_projects/Speech-To-Text-Ctranslate2_GPU/tools/jev_router/router.py) + [`ctx.py`](file:///D:/Apps/Development/py_projects/Speech-To-Text-Ctranslate2_GPU/tools/jev_router/ctx.py), tuyệt đối không đọc lan man toàn bộ dự án gây phình cửa sổ ngữ cảnh.

## Quy tắc thép (Hard Invariants)

1. **CẤM quét toàn repo trước khi Route**:
   - Không được chạy `Get-ChildItem -Recurse`, `Select-String` trên toàn `src/`, hoặc mở đọc hàng loạt file khi chưa có kết quả từ `router.py route`.
2. **Khóa phạm vi file**:
   - Chỉ được đọc và sửa các file nằm trong `target_files` do `router.py route` trả về.
   - Cần **thân hàm** của 1 file callee ngoài `target_files` (bugfix thường nằm ở tầng dưới)? Được mở **tối đa 1 file, ≤60 dòng quanh điểm nghi vấn**, và phải khai báo trong báo cáo cuối: `Mở rộng: <file>:<a-b> — <lý do>`. Không khai báo = vi phạm.
3. **Đọc tiết kiệm theo khoảng dòng**:
   - Với file dài (như `visual_timeline.py`, `main_window.py`, `theme.py`, `media_io.py`, `system_settings_dialog.py`), tìm số dòng trước (`grep` hoặc `ctx.py --sig --only <hàm>`) rồi đọc **≤60 dòng mỗi lần**.
   - Không đọc nguyên cả file lớn; không đọc lại dải đã đọc (tra lại trong ngữ cảnh đã có).
   - File test: `grep` tên test/helper, chỉ đọc ≤40 dòng quanh chỗ cần — **không đọc trọn file test**.
4. **Ngân sách ngữ cảnh**: xem mục dưới. Chạm trần thì **dừng và báo**, không lén đọc thêm và không đoán bừa.
5. **Giữ `RUNTIME_ABI = 1`**:
   - Không thêm thư viện bên thứ ba mới vào `src/`.

---

## Ngân sách ngữ cảnh & thứ tự nguồn thông tin (bắt buộc)

- **Trước khi đọc, phải nêu câu hỏi**: "Tôi cần biết ___ để quyết định ___". Không nêu được thì không đọc.
- **Thứ tự nguồn cố định** (rẻ → đắt, dừng ngay khi đủ):
  1. Kết quả chạy / log / traceback (1 lệnh, ~5 dòng) — nguồn sự thật rẻ nhất.
  2. `grep` chỗ gọi hàm (3–5 dòng mỗi chỗ).
  3. Test có sẵn (fixture + assert) — ngữ cảnh nén, lại kiểm chứng được.
  4. Tầng B `ctx.py --sig ... --only <hàm>` (~20 dòng).
  5. Tầng C thân hàm: **≤60 dòng** quanh điểm nghi vấn.
- **Trần mỗi phiên**: bugfix ≤1.200 dòng mã nguồn; `git diff` in **1 lần** khi chốt; pytest bộ hẹp trước, bộ đầy đủ 1 lần cuối.
- **Nhịp chạy test (đừng đốt thời gian)**: khi đang sửa, chỉ chạy **bộ hẹp theo module vừa chạm** (2–3 file test liên quan, ~10–20s). **Bộ đầy đủ chạy đúng 1 lần** ngay trước `gate`/commit — không chạy full sau mỗi lần sửa, và không chạy full để "xem có flaky không" (xem mục test flaky ở dưới).
- **Chạm trần** → dừng, báo người dùng: còn giả thuyết nào, cần đọc thêm bao nhiêu dòng ở đâu, xin phép.

## Tái hiện lỗi tối thiểu (mọi loại bugfix)

1. **1 lệnh** `python -c "..."` — không tạo file `.py` tạm (mỗi file tạm nằm lại vĩnh viễn trong ngữ cảnh).
2. Chưa ra: thêm test vào **file test hiện có** (dùng fixture sẵn), chạy `pytest -k <tên_test>`.
3. Tối đa **3 lần thử**; sau đó **DỪNG** và hỏi người dùng: loại file/container + mã codec + **nguyên văn thông báo lỗi**. Một câu hỏi (~20 token) thường thay được ~10k token dò.
4. Chưa viết được test đỏ = chưa hiểu lỗi => **cấm sửa**.
5. Bugfix media: dùng sẵn hàm chẩn đoán, không viết script:
   ```powershell
   .\.venv\Scripts\python.exe -c "from src.audio import media_io; print(media_io.probe_media_streams(r'<file>'))"
   ```

---

## Quy ước cứng của dự án (luôn áp dụng, `router.py route` cũng in ra)

- Trả lời người dùng **bằng tiếng Việt**.
- **KHÔNG render/xuất bản media cuối** khi người dùng chưa đồng ý; bản thử ghi vào thư mục tạm.
- **KHÔNG commit** `config/system_settings.json`, `.env.jev`, `_AI_Context_Export/`. Sao lưu và khôi phục `system_settings.json` quanh mọi lần chạy thử có thể chạm vào nó.
- Phát hành **chỉ khi người dùng yêu cầu**. **KHÔNG** xóa/di chuyển/ghi đè tag đã đẩy; CI lỗi thì phát hành số mới.
- Mọi thay đổi hành vi phải có test; không ghi đè tệp nguồn của người dùng; việc nặng chạy ngoài luồng giao diện.
- **Có sửa đổi là commit**: mỗi việc xong và đã qua kiểm tra thì commit ngay (một nhóm việc một commit), chỉ add đúng tệp của việc đó. Không tự `git push` khi chưa được yêu cầu; trước khi đẩy quét khóa API trong diff.
- Test `test_full_e2e.py` (6 ca `TestCLISubprocess`) lỗi sẵn từ trước, không dùng làm cổng.
- **Test flaky do timing (không phải hồi quy)**: `test_rechunk_performance.py::test_single_source_rechunk_settings_page_and_compact_card` đo chiều cao trang sau `QTimer 230ms` + `QEventLoop`; chạy full bộ thỉnh thoảng fail, chạy lẻ thì pass. Gặp fail ở ca này: chạy lẻ để xác nhận, **không** sửa code theo nó.
- Mở `SystemSettingsDialog` (kể cả trong test) sẽ **ghi lại** `config/system_settings.json` bằng giá trị mặc định đã chuẩn hoá ⇒ sau khi chụp ảnh/chạy test phải `git checkout -- config/system_settings.json` trước khi commit.

## 7 loại tác vụ

| Loại | Dùng khi | Tệp |
|---|---|---|
| `crud` | dự án .sesproj, preset, cài đặt, xuất/nhập phụ đề | Jev chọn |
| `bugfix` | lỗi logic/crash/treo/sai mốc thời gian | Jev chọn |
| `optimize` | tăng tốc, tách module, giữ nguyên hành vi | Jev chọn |
| `ui` | bố cục, theme, menu, timeline | Jev chọn (+ `menu_snapshot`) |
| `media_export` | xuất/gộp/render, nối gói tin, mix âm thanh | cố định: `media_merge.py`, `timeline_mapping.py`, `media_io.py`, `main_window.py` |
| `release` | phát hành phiên bản | cố định: `version.py`, `release-patch.yml`, `build_patch.py` |
| `tooling` | `ctx.py`, router/rules, skill, đóng gói, CI | cố định: `ctx.py`, `router.py`, `rules.json`, `skills/jev-script-extractor-dev/SKILL.md` |

Với `release`/`media_export`/`tooling`, `route` in thêm **Checklist** các bước bắt buộc; làm đủ từng bước.

### Quy trình phát hành (khi người dùng nói "phát hành vX.Y.Z")
1. Kiểm tra (không đổi gì): `.\.venv\Scripts\python.exe tools\release\release.py X.Y.Z --notes "ghi chú" --files <các tệp thuộc thay đổi>`. Lệnh này tự kiểm số phiên bản, tag chưa tồn tại (local + remote), nhánh `main`, tệp riêng, thư viện bên thứ ba mới, và chạy pytest + menu_snapshot + regression + selfcheck.
2. Báo kế hoạch cho người dùng; có lỗi thì sửa, không bỏ qua.
3. Khi đã được yêu cầu phát hành: chạy lại đúng lệnh đó kèm `--execute` (tăng `APP_VERSION`, commit `release: vX.Y.Z - ghi chú`, tag mới, push main + tag, chờ CI, đối chiếu `latest.json`).
4. Thư viện mới => không phát hành patch (cần `tools/build/build_pipeline.py`). CI lỗi hoặc cần quay lui => phát hành SỐ KẾ TIẾP; không xóa/di chuyển tag.

### Đổi tên / đồng bộ skill
Có **hai cặp** `SKILL.md` phải giống hệt nhau (byte-for-byte):

| Skill | Bản trong repo (version control) | Bản đang dùng ở home |
|---|---|---|
| CLI (`jev-script-extractor-cli`) | `agent-harness/.../skills/SKILL.md` | `~/.agents/skills/jev-script-extractor-cli/SKILL.md` |
| Workflow (`jev-script-extractor-dev`) | `agent-harness/.../skills/jev-script-extractor-dev/SKILL.md` | `~/.agents/skills/jev-script-extractor-dev/SKILL.md` |

Sửa bản home rồi **copy đè** bản repo (hoặc ngược lại) trong cùng một lần — `test_jev_router.py` kiểm tra cả hai cặp. Chỉ skill CLI được `tools/build/build_pipeline.py` đóng gói vào dist; skill workflow là tài liệu dev. Đổi tên skill thì sửa cả `~/.claude/CLAUDE.md`, liên kết trong `~/.claude/skills` và `tools/build/build_pipeline.py`.

## Quy trình 4 bước bắt buộc

### Bước 1: Định tuyến bằng Jev (`route`)
Chạy từ thư mục gốc `D:\Apps\Development\py_projects\Speech-To-Text-Ctranslate2_GPU`:
```powershell
.\.venv\Scripts\python.exe tools\jev_router\router.py route "<yêu cầu gốc của người dùng>"
```
- **Windows: luôn đặt `$env:PYTHONIOENCODING="utf-8"`** (và `$env:PYTHONUTF8="1"`) trước mọi lệnh `router.py`/`ctx.py`. Thiếu biến này, lệnh chết ngay ở dòng in yêu cầu: `UnicodeEncodeError: 'charmap' codec can't encode ...`.
- **Yêu cầu nhiều ý → `route` từng ý một** (mỗi ý là một phạm vi/commit riêng), không gộp 3–4 việc vào 1 lần route: gộp thì `target_files` chỉ đúng cho 1–2 ý, các ý còn lại không có phạm vi.
- Nếu `target_files` **không khớp màn hình/tệp đang thấy trên UI** (routing trượt, vd "tab cài đặt" lại trả `scripteditor/panel.py`), route lại bằng câu mô tả đúng màn hình + tên hàm/nhãn hiển thị; vẫn trượt thì báo người dùng và khai báo rõ tệp ngoài phạm vi ở báo cáo cuối.
- Nếu máy chưa đặt `JEV_API_KEY` (hoặc `TYPESAFE_API_KEY` / `OPENROUTER_API_KEY`) trong môi trường hoặc `.env.jev`, báo cho người dùng biết (hoặc dùng thêm `--dry-run` nếu người dùng đồng ý chạy thử ngoại tuyến).
- Ghi nhận 3 đầu ra từ lệnh trên:
  1. `task_type`: `crud` | `bugfix` | `optimize` | `ui`
  2. `target_files`: 1–4 tệp được phép mở
  3. `gate_rules` + `Lenh test`

### Công cụ ngữ cảnh `ctx.py` (cùng một file cho người và AI, không cần menu) — mở dần theo 3 tầng
```powershell
# A. BẢN ĐỒ (~9k token): 1 dòng/file = đường dẫn, số dòng, mục đích, tên công khai. Chỉ để định tuyến.
.\.venv\Scripts\python.exe tools\jev_router\ctx.py --jev
# B. CHỮ KÝ (~1-5k token/file): tham số+kiểu (IN), kiểu trả về (OUT), số dòng Lxxx, Signal Qt, tên hàm private. In thẳng ra màn hình.
.\.venv\Scripts\python.exe tools\jev_router\ctx.py --sig "src/audio/audio_engine.py,audio_station_bar.py" --only ten_ham
# C. MÃ NGUỒN: chỉ đúng dải dòng cần sửa (hoặc cả file nếu bỏ :a-b). --stdout = in thẳng, không ghi tệp.
.\.venv\Scripts\python.exe tools\jev_router\ctx.py --step 2 --pick "src/audio/audio_engine.py:233-300" --stdout
```
- Đi đúng thứ tự A → B → C và chỉ xuống tầng sau cho file trong `target_files`. Lấy số dòng `Lxxx` từ tầng B để cắt dải dòng cho tầng C; **không** lấy cả file lớn.
- Tầng A/C ghi vào `_AI_Context_Export/` (`Jev_Context.txt`, `Step2_Merged_Context.txt`); riêng tầng B in ra màn hình. Thêm `--stdout` cho tầng C để **in thẳng** — đừng ghi rồi đọc lại (trả tiền 2 lần cho cùng nội dung).
- `--jev --include tools,docs` đưa lại thư mục mặc định bị loại (tests, docs, tools, config...).

### Bước 2: Đọc đúng dải dòng cần thiết (tầng 3 do Jev chọn)
`route` đã in sẵn mục `Doan can doc (tang 3)` (hàm + dải dòng) và lệnh `Doc bang`; chạy đúng lệnh đó. Chỉ khi thiếu mới dùng cách dưới.
- Lấy số dòng từ tầng B (`ctx.py --sig`) rồi đọc dải dòng bằng tầng C (`--pick file:a-b`) hoặc `read_file(StartLine, EndLine)`; chỉ dùng `Select-String` trên từng tệp trong `target_files` khi thiếu số dòng.

### Bước 3: Sửa code theo đúng `gate_rules`
- **Nếu `crud`**: kiểm tra đầu vào rỗng/lỗi đường dẫn, ghi tệp atomic (`.tmp` + `os.replace`), giữ tương thích dữ liệu cũ và chữ ký hàm công khai.
- **Nếu `bugfix`**: sửa đúng nguyên nhân gốc, bảo toàn các nhánh biên (`None`, mảng rỗng, hủy giữa chừng, đóng luồng/tài nguyên), không rò rỉ bí mật/ABI, viết test tái hiện lỗi.
- **Nếu `optimize`**: giữ nguyên hành vi và kiểu dữ liệu đầu ra, kiểm soát giới hạn thread/cache/lock, không over-engineer.
- **Nếu `media_export`**: đường nối nhanh chỉ khi chắc chắn chính xác, còn lại rơi về dựng lại; test màu khung hình tại chỗ nối, tần số/độ dài; dọn tệp dở dang khi lỗi/hủy.
- **Nếu `release`**: làm đúng Checklist phát hành ở trên, không đụng tag cũ.
- **Nếu `tooling`**: giữ **cả hai cặp SKILL** giống hệt nhau (bảng ở mục "Đổi tên / đồng bộ skill"); chạy `test_jev_router.py` (kiểm tra mọi tệp `src/` và mọi test đã được gắn nhóm trong `rules.json`, hai cặp SKILL đồng bộ, `gate` nhận đủ 7 loại).
- **Mọi loại**: `gate` còn hỏi 5 câu chung (có test, không chặn luồng UI, đường dẫn tiếng Việt/khoảng trắng & không ghi đè nguồn, tương thích .sesproj cũ, không lộ khóa/tệp riêng).
- **Nếu `ui`**: dùng token `@{role}` từ `theme.py` / `design_tokens.py` (hỗ trợ Light & Dark), dọn dẹp signal Qt an toàn, không phá baseline menu.
  - **Tự kiểm bằng ảnh, đừng đoán**: render offscreen rồi mở ảnh ra xem trước khi báo xong.
    ```powershell
    $env:QT_QPA_PLATFORM="offscreen"
    .\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, r'<repo>'); from PySide6.QtWidgets import QApplication; app=QApplication([]); from src.ui.theme import APP_QSS; from src.ui.theme_manager import theme; theme.install(app, APP_QSS, 'light'); <dựng widget>; w.resize(1180,760); w.show(); app.processEvents(); w.grab().save(r'<temp>\shot.png')"
    ```
  - Đối chiếu với widget chuẩn đã có (`#mediaPoolTree` cho bảng/lưới, `#settingsCard` cho khối cài đặt) trước khi tự đặt style mới.

### Bước 4: Hậu kiểm bằng Jev Gate & Test xác định (`gate --run-checks`)
Trước khi kết thúc và báo cáo cho người dùng, **bắt buộc** chạy:
```powershell
.\.venv\Scripts\python.exe tools\jev_router\router.py gate "<yêu cầu gốc>" --task <task_type> --run-checks
```
*(Khi chạy thử ngoại tuyến không có key, thêm `--dry-run`.)*
- **`gate` chỉ đọc `git diff` CHƯA commit** (không có `--base`). Vì vậy thứ tự đúng là: **test xanh → `gate` → commit**. Nếu đã lỡ commit trước: `git reset --mixed HEAD~N` (giữ nguyên file trong working tree) → chạy `gate` → commit lại đúng nhóm việc. Commit rồi mới gate sẽ nhận `"Không có thay đổi git diff nào để kiểm duyệt."` và mất oan 1 lượt chấm.
- `--run-checks` tự chạy `compileall` + `menu_snapshot.py` + **toàn bộ pytest**, nên **không** cần chạy full suite thêm lần nữa ngay trước đó.
- Ngưỡng PASS là **0,70 cho mọi quy tắc**; điểm do LLM chấm nên **dao động ±0,1 mỗi lần** và mỗi lần chạy gửi **toàn bộ diff** cho Jev — vì vậy **chạy tối đa 2 lần**: lần 1 sau khi test xanh, nếu dưới ngưỡng thì **sửa code** (thêm test nhánh biên, tách hàm cho rõ) rồi chạy lần 2. Vẫn dưới ngưỡng thì báo người dùng kèm bảng điểm, **không reroll**.
- **Đừng đuổi theo ±0,1**: quy tắc dao động mạnh trong phiên thực tế là `signal_lifecycle` (0,41 → 0,81 sau khi bỏ `lambda` trong `destroyed.connect` và thêm hàm dọn dẹp) và `common_paths`. Chỉ sửa khi có **khuyết điểm thật** trong diff (vd thêm test đường dẫn có dấu tiếng Việt + khoảng trắng); hết lỗi thật thì dừng, báo điểm.
- Nếu `gate` trả mã lỗi `2` (`FAIL`): đọc rõ quy tắc nào dưới ngưỡng, sửa lại đúng điểm đó trong code (giới hạn 2 lần như trên) sao cho `PASS`, và cả bộ kiểm tra (`compileall`, `menu_snapshot.py`, `pytest`) thoát mã `0`.
