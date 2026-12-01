import os
import sys
import logging
from logging.handlers import RotatingFileHandler
from src.core.utils import AppEnvironment

# Hằng số cấu hình Log
LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "app.log"
MAX_BYTES = 5 * 1024 * 1024  # 5 MB
BACKUP_COUNT = 3             # Giữ lại tối đa 3 file log cũ (app.log.1, app.log.2...)

def get_log_dir() -> str:
    """Xác định thư mục lưu log an toàn bất kể đang chạy .py hay file đóng gói .exe."""
    base_dir = AppEnvironment.get_base_dir()
    log_dir = os.path.join(base_dir, LOG_DIR_NAME)
    os.makedirs(log_dir, exist_ok=True)
    return log_dir

def setup_global_logger() -> logging.Logger:
    """
    Khởi tạo Logger tập trung chuẩn Singleton cho toàn bộ hệ thống.
    """
    logger = logging.getLogger("STT_App")
    logger.setLevel(logging.DEBUG)

    # Tránh gắn lặp lại handlers nếu hàm được gọi nhiều lần
    if logger.handlers:
        return logger

    log_format = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(filename)s:%(lineno)d] - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # 1. Ghi ra File xoay vòng (Rotating File Handler)
    log_file_path = os.path.join(get_log_dir(), LOG_FILE_NAME)
    file_handler = RotatingFileHandler(
        log_file_path,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.INFO) # Lưu từ mức INFO trở lên vào File
    file_handler.setFormatter(log_format)
    logger.addHandler(file_handler)

    # 2. In ra Console (Chỉ bật khi Dev chạy trực tiếp từ source, tắt hoàn toàn trên EXE Production)
    if not AppEnvironment.is_frozen() and sys.stdout is not None:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.DEBUG)
        console_handler.setFormatter(log_format)
        logger.addHandler(console_handler)

    return logger

# Export sẵn đối tượng logger dùng chung cho toàn bộ dự án
logger = setup_global_logger()