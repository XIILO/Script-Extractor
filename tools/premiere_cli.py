# -*- coding: utf-8 -*-
import os
import sys
import json
import argparse
from pathlib import Path

# Đảm bảo đường dẫn gốc của project được nạp vào sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.types import ProcessingOptions, RuntimePaths
from src.core.logger import logger
from src.engines.model_manager import ModelManager
from src.processors.chunk_builder import ChunkBuilder
from src.services.subtitle_service import SubtitleService

def main():
    parser = argparse.ArgumentParser(description="Premiere Pro STT CLI Bridge")
    parser.add_argument("--media", required=True, help="Đường dẫn tệp âm thanh/video nguồn")
    parser.add_argument("--lang", default=None, help="Mã ngôn ngữ (vi, en, zh,... hoặc None để tự nhận diện)")
    parser.add_argument("--model", default="", help="Tên định danh model Whisper")
    parser.add_argument("--device", default="auto", help="cuda hoặc cpu")
    parser.add_argument("--output-dir", default="", help="Thư mục lưu phụ đề SRT đầu ra")
    
    args = parser.parse_args()
    media_path = os.path.abspath(args.media)
    
    if not os.path.exists(media_path):
        print(json.dumps({"success": False, "error": f"Tệp media không tồn tại: {media_path}"}, ensure_ascii=False))
        sys.exit(1)

    try:
        paths = RuntimePaths.detect()
        model_mgr = ModelManager(paths.model_dir)
        available_models = model_mgr.scan_available_models()
        
        engine = model_mgr.get_engine()
        chunk_builder = ChunkBuilder()
        subtitle_service = SubtitleService(engine=engine, chunk_builder=chunk_builder)
        
        # Chuẩn hóa ngôn ngữ nhận diện
        lang_code = args.lang.strip() if args.lang and args.lang.strip().lower() not in ["auto", "none", "null"] else None
        
        options = ProcessingOptions(
            language_code=lang_code,
            device=args.device,
            output_format="srt",
            connect_outputs=False,
            punctuation_enhanced=True,
            natural_break_use_punctuation=True
        )
        
        output_dir = os.path.abspath(args.output_dir) if args.output_dir else os.path.dirname(media_path)
        os.makedirs(output_dir, exist_ok=True)
        base_name = os.path.splitext(os.path.basename(media_path))[0]
        target_srt_path = os.path.join(output_dir, f"{base_name}_premiere_caption.srt")
        
        output_configs = {
            media_path: {"new_path": target_srt_path}
        }
        
        def on_progress(msg: str, val: float | None = None):
            # Bắn log progress ra stderr để không làm vỡ định dạng JSON ở stdout
            pct = f" [{int(val * 100)}%]" if val is not None else ""
            sys.stderr.write(f"{msg}{pct}\n")
            sys.stderr.flush()
            
        generated_files = subtitle_service.process_files(
            paths=[media_path],
            options=options,
            on_progress=on_progress,
            output_formats=["srt"],
            output_configs=output_configs
        )
        
        if generated_files and os.path.exists(generated_files[0]):
            final_srt = os.path.abspath(generated_files[0])
            print(json.dumps({
                "success": True,
                "srt_path": final_srt,
                "media_path": media_path,
                "message": "Nhận diện phụ đề thành công."
            }, ensure_ascii=False))
            sys.exit(0)
        else:
            print(json.dumps({"success": False, "error": "Không có tệp phụ đề nào được tạo ra."}, ensure_ascii=False))
            sys.exit(2)
            
    except Exception as e:
        logger.error(f"Lỗi thực thi premiere_cli: {e}", exc_info=True)
        print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(3)

if __name__ == "__main__":
    main()
