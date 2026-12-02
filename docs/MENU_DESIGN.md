# Thiết kế menu chuột phải (timeline & phụ đề)

Mục tiêu: một người dùng mới đoán được lệnh nằm ở đâu **mà không cần thử**; người dùng quen không bị đổi chỗ.
Phạm vi: menu chuột phải trên timeline, khối phụ đề, clip, track, thước đo, marker.

## 1. Năm quy tắc

1. **Mỗi đối tượng có đúng một nhóm lệnh.** Không có lệnh nào xuất hiện ở hai nhóm.
2. **Đối tượng vừa bấm thì lệnh của nó nằm thẳng cấp 1 (inline); các nhóm khác là menu con.**
   Bấm lên khối phụ đề → nhóm "Biên tập" inline. Bấm lên track → nhóm "Track" inline. Bấm trong vùng In/Out → nhóm "Vùng" inline.
3. **Mục không dùng được thì hiện mờ + lý do**, không ẩn: `(chưa đặt I/O)`, `(cần ≥ 2 câu)`, `(trống)`,
   `(đang tắt)`, `(đang xử lý)`, `(không có video)`. Ẩn chỉ khi **cả nhóm** không có đối tượng
   (không có phụ đề → không có nhóm "Biên tập").
4. **Một lệnh = một nhãn + một icon + một hàm điều kiện**, dùng chung cho menu và handler.
   Thêm lệnh mới không được tạo nhãn thứ hai cho lệnh cũ.
5. **Đề xuất theo ngữ cảnh**: mục hợp nhất đứng đầu và mang hậu tố `(Đề xuất)`.
   Không đổi thứ tự nhóm, chỉ đổi thứ tự trong nhóm.

## 2. Thứ tự nhóm cố định

`Tạo → Biên tập → Xuất → Vùng → Track`

Nhóm của đối tượng vừa bấm được kéo lên đầu và inline; các nhóm còn lại giữ đúng thứ tự trên.

## 3. Menu theo từng đối tượng

### 3.1. Track trống (bấm vào vùng trống của track)
```
Track A1 (Audio)
  Khoá track A1
  Tắt tiếng track A1
  ───
  Hút nam châm (Snap)  S
──
Tạo ▸
Biên tập ▸            (mờ nếu chưa có phụ đề)
Xuất ▸
Vùng ▸
Dải Marker ▸
Ngôn ngữ ▸
```

### 3.2. Thước đo, bấm trong vùng In/Out (nhóm "Vùng" inline)
```
Đặt / xoá điểm In/Out ▸
    Đặt điểm In tại đây (0:15.000)  I
    Đặt điểm Out tại đây (0:15.000)  O
    ───
    Xoá điểm In
    Xoá điểm Out
    Xoá cả vùng In/Out  Ctrl+Shift+X
Đồng bộ In/Out theo clip (Sync)
──
Tạo phụ đề ▸
Xuất In/Out ▸
Gán ngôn ngữ ▸
Tạo marker vùng
```

Lệnh đặt và xoá điểm nằm chung một menu con: cấp 1 không còn 5 dòng rời rạc, và mọi thao tác
trên cùng một đối tượng (hai điểm In/Out) nằm một chỗ.

### 3.3. Khối phụ đề (nhóm "Biên tập" inline)
```
Cắt tại playhead  C            (chỉ hiện khi playhead nằm trong khối)
Gộp phụ đề ▸
Snap khít (< 0.8s) ▸
Chia lại câu ▸
Tái cấu trúc nhanh (<phạm vi>) ▸
Kiểu chữ (<phạm vi>) ▸
──
Tạo ▸
Xuất ▸
Vùng ▸
Track ▸
```

### 3.4. Clip (nhóm "Clip" inline)
```
Chọn clip / Bỏ chọn
Bật/Tắt clip  Shift+E
Liên kết media…
Tạo phụ đề ▸
──
Tạo ▸
Xuất (clip) ▸
Track ▸
```

### 3.5. Marker
```
Marker: <tên> (<khoảng>)
  Đổi tên / Ghi chú
  Tạo phụ đề vùng marker này
  Xuất vùng marker này ▸
  ───
  Xoá marker  Delete
```

## 4. Nhãn chuẩn (không đặt tên thứ hai)

| Lệnh | Nhãn duy nhất | Ghi chú |
|---|---|---|
| Tạo phụ đề | `Tạo phụ đề` | 3 mục con: `Vùng In/Out (…)`, `Toàn bộ Timeline (N clip A1)`, `Clip đang chọn (N clip)` |
| Xuất SRT | `Xuất SRT (N câu)…` | mở cascade chọn mốc giờ khi xuất một phần |
| Xuất video | `Xuất Video ▸` | `Có tiếng (gốc)`, `Không tiếng` |
| Xuất audio | `Xuất Audio ▸` | `Gốc (Stream Copy)`, `WAV 48kHz`, `MP3 192kbps` |
| Video + SRT | `Xuất toàn bộ (Video + SRT khớp)…` | chỉ bật khi vùng nằm trong đúng 1 đoạn video, tốc độ 1.0 |
| Chia lại câu | `Chia lại câu ▸` | chọn phạm vi rồi mở hộp thoại |
| Tái cấu trúc nhanh | `Tái cấu trúc nhanh (<phạm vi>) ▸` | 4 preset, áp dụng ngay |
| Ngôn ngữ | `Gán ngôn ngữ ▸` | `Tự động từng đoạn` đứng đầu |
| Marker vùng | `Tạo marker vùng` | mờ khi chưa đặt I/O |

Không dùng chữ "(AI)" trong nhãn lệnh. AI là cách thực hiện, không phải tên chức năng.

## 5. Từ vựng trạng thái (dùng đúng 6 chuỗi này)

| Chuỗi | Khi nào |
|---|---|
| `(chưa đặt I/O)` | cần vùng In/Out mà chưa có |
| `(cần ≥ 2 câu)` | lệnh cần ít nhất 2 khối |
| `(trống)` | không có nội dung trong phạm vi |
| `(đang tắt)` | người dùng đã tắt (disable) đối tượng |
| `(đang xử lý)` | đang chạy tác vụ, tạm khoá |
| `(không có video)` / `(không có âm thanh)` | media thiếu luồng cần thiết |

## 6. Điều kiện dùng chung (`can_*`)

| Hàm | Dùng cho | Nguồn |
|---|---|---|
| `video_export_spans()` | bật/tắt "Xuất toàn bộ" | `services/timeline_mapping.py` (đã có) |
| `can_generate(ctx)` | nhóm Tạo | clip A1 trong phạm vi |
| `can_edit_captions(ctx)` | nhóm Biên tập | số khối > 0 |
| `can_merge(ctx)` / `can_snap(ctx)` | Gộp / Snap | số khối ≥ 2 |
| `can_rechunk(ctx)` | Chia lại câu | số khối > 0 và không bận |

Menu **và** handler gọi cùng hàm. Đây là bài học từ lỗi "menu bật nhưng handler từ chối" (đã sửa).

## 7. Lộ trình

| Bước | Việc | Nghiệm thu |
|---|---|---|
| 0 ✅ | `tools/menu_snapshot.py` chụp 5 kịch bản | chạy OK |
| 1 | Chuẩn hoá quy tắc trên code hiện tại: bỏ ẩn tuỳ hứng, gộp nhãn trùng, thống nhất inline | snapshot diff chỉ là nhãn có chủ ý |
| 2 | Rút `MenuContext` + `ActionSpec` cho menu timeline | snapshot diff = 0 |
| 3 | Chuyển `caption_menu` sang cùng registry, xoá builder chết | snapshot diff = 0 |

## 8. Không làm

- Không gộp tất cả thành menu phẳng một cấp (25 mục).
- Không ép mọi menu có cùng danh sách lệnh — chỉ cùng **quy tắc**.
- Không đổi phím tắt, không đổi vị trí lệnh đang quen dùng nếu không có lý do.
