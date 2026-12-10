import os
import sys
import re

def run_diagnostics(srt_path):
    print(f"\n[{'='*40}]")
    print(f"CHẨN ĐOÁN SRT CHO PREMIERE PRO: {srt_path}")
    print(f"[{'='*40}]\n")

    if not os.path.exists(srt_path):
        print("❌ LỖI: File không tồn tại!")
        return

    with open(srt_path, 'rb') as f:
        raw_bytes = f.read()

    print(f"📦 Kích thước file: {len(raw_bytes)} bytes")
    has_bom = raw_bytes.startswith(b'\xef\xbb\xbf')
    print(f"🔤 Ký tự BOM (UTF-8-SIG): {'CÓ' if has_bom else 'KHÔNG'}")

    crlf_count = raw_bytes.count(b'\r\n')
    lf_count = raw_bytes.count(b'\n') - crlf_count
    print(f"⏎ Ngắt dòng: CRLF={crlf_count}, LF={lf_count}")

    content = raw_bytes.decode('utf-8-sig', errors='ignore')
    blocks = content.replace('\r\n', '\n').replace('\r', '\n').split('\n\n')
    
    print(f"\n🔍 Quét cấu trúc {len(blocks)} khối phụ đề...")
    
    time_pattern = re.compile(r'(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})')
    
    def to_ms(t_str):
        p = t_str.replace(',', ':').replace('.', ':').split(':')
        return int(p[0])*3600000 + int(p[1])*60000 + int(p[2])*1000 + int(p[3])

    last_end = -1
    errors = 0

    for i, block in enumerate(blocks):
        lines = block.strip().split('\n')
        if not lines or lines == ['']:
            continue
            
        if len(lines) < 3:
            print(f"  ⚠️ Khối {i+1} thiếu dữ liệu.")
            errors += 1
            continue
            
        time_match = time_pattern.search(lines[1])
        if not time_match:
            print(f"  ❌ Khối {i+1} sai định dạng Timecode.")
            errors += 1
            continue
            
        start_ms = to_ms(time_match.group(1))
        end_ms = to_ms(time_match.group(2))
        text = "\n".join(lines[2:]).strip()
        if not text:
            print(f"  ❌ Khối {i+1} bị trống nội dung chữ!")
            errors += 1
        if start_ms >= end_ms:
            print(f"  ❌ Khối {i+1}: Thời gian Start >= End!")
            errors += 1
        if start_ms < last_end:
            print(f"  ⚠️ Khối {i+1}: Bị đè thời gian lên khối trước đó (Overlap)!")
            errors += 1
            
        last_end = end_ms

    if errors == 0 and has_bom and lf_count == 0:
        print("\n✅ File SRT này HOÀN HẢO về mặt kỹ thuật.")
    else:
        print(f"\n⚠️ Phát hiện {errors} lỗi cấu trúc có thể khiến Premiere văng Generic Error.")

if __name__ == '__main__':
    if len(sys.argv) > 1:
        run_diagnostics(sys.argv[1])
    else:
        print("Cách dùng: python tools/diagnostics/diagnose_srt.py <đường_dẫn_file_srt>")
