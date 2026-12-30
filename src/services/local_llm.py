# -*- coding: utf-8 -*-
"""
LLM tích hợp sẵn: Gemma 4 E2B (Apache 2.0) chạy bằng llama-server của llama.cpp (MIT), nằm trong <thư mục model>/llm/.
App tự bật tiến trình khi có tính năng cần tới và tự tắt khi rảnh, nên không cần LM Studio/Ollama.

Chạy bằng tiến trình riêng thay vì thư viện Python: bản vá nhẹ không phải đổi RUNTIME_ABI, và model (~3,4 GB RAM)
trả hết bộ nhớ ngay khi tắt.
"""
from __future__ import annotations

import atexit
import ctypes
import hashlib
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from typing import Callable, Optional

from src.core.logger import logger
from src.core.types import RuntimePaths
from src.core.utils import logical_cpu_cores, physical_cpu_cores

DEFAULT_MODEL_ID = "gemma-4-e2b"
MODEL_LABEL = "Gemma 4 E2B"
MODEL_FILENAME = "gemma-4-E2B-it-Q4_K_M.gguf"
# Ghim đúng phiên bản: repo này từng được tải lại nhiều lần với nội dung khác nhau
MODEL_URL = ("https://huggingface.co/lmstudio-community/gemma-4-E2B-it-GGUF/resolve/"
             "66ee44336782621c346729222021d224053ad45f/" + MODEL_FILENAME)
MODEL_SIZE_BYTES = 3_427_877_696
MODEL_SHA256 = "6c950d754366dd8b372fd17a40497ba5f130a46d833b4c5bccc9f6bb6382ce1e"

BUILTIN_MODELS: dict[str, dict] = {
    "gemma-4-e2b": {
        "label": MODEL_LABEL,
        "filename": MODEL_FILENAME,
        "url": MODEL_URL,
        "size_bytes": MODEL_SIZE_BYTES,
        "sha256": MODEL_SHA256,
    },
    "qwen3.5-4b-q4": {
        "label": "Qwen 3.5 4B Q4",
        "filename": "Qwen3.5-4B-Q4_K_M.gguf",
        "url": ("https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/"
                "e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf"),
        "size_bytes": 2_740_937_888,
        "sha256": "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
    },
    "qwen3.5-2b-q4": {
        "label": "Qwen 3.5 2B Q4 (Nhẹ & Nhanh)",
        "filename": "Qwen3.5-2B-Q4_K_M.gguf",
        "url": ("https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/"
                "f6d5376be1edb4d416d56da11e5397a961aca8ae/Qwen3.5-2B-Q4_K_M.gguf"),
        "size_bytes": 1_280_835_840,
        "sha256": "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
    },
}


def resolve_model_id(model_id: str | None) -> str:
    key = (model_id or "").strip().lower()
    return key if key in BUILTIN_MODELS else DEFAULT_MODEL_ID


def get_model_spec(model_id: str | None = None) -> dict:
    key = resolve_model_id(model_id)
    if key == DEFAULT_MODEL_ID:
        return {
            "id": key,
            "label": MODEL_LABEL,
            "filename": MODEL_FILENAME,
            "url": MODEL_URL,
            "size_bytes": MODEL_SIZE_BYTES,
            "sha256": MODEL_SHA256,
        }
    return {"id": key, **BUILTIN_MODELS[key]}


def list_builtin_models() -> list[dict]:
    return [get_model_spec(k) for k in BUILTIN_MODELS]

RUNTIME_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b13689/llama-b13689-bin-win-vulkan-x64.zip"
RUNTIME_SIZE_BYTES = 31_168_276
RUNTIME_SHA256 = "3511cbf8e60bcaa85bc11d5ad52ac5f1524992f76ff96f260975c1d8215c00f5"
SERVER_EXE = "llama-server.exe"
# Chỉ lấy phần llama-server cần; gói gốc còn hơn chục công cụ dòng lệnh khác
_RUNTIME_FILE_RE = re.compile(
    r"^(llama-server(-impl)?\.(exe|dll)|llama(-common)?\.dll|mtmd\.dll|libomp\.dll|ggml(?!-rpc)[\w-]*\.dll|LICENSE.*)$")

# GPU tích hợp (Intel Iris Xe) nạp model lâu gấp 5 và đọc đầu vào chậm gấp 10 lần CPU: chỉ dùng GPU rời
_DISCRETE_GPU_RE = re.compile(r"nvidia|geforce|quadro|\brtx\b|radeon\s*(\(tm\)\s*)?(rx|pro)\b|\barc\b.*\b[ab]\d{3}", re.IGNORECASE)

START_TIMEOUT_SEC = 180.0
# Nạp lại chỉ mất ~4 giây nên tắt sớm để trả RAM; phải dài hơn BUILTIN_TIMEOUT_SEC để không cắt ngang lượt đang trả lời
IDLE_STOP_SEC = 300.0

# Dịch chỉ cần ~500 token, nhưng AI Chat có thể nhận cả kịch bản dài; 8192 chỉ tốn thêm ~40 MB so với 2048 và không chậm hơn
CONTEXT_TOKENS = 8192
MAX_REPLY_TOKENS = 2048  # Model nhỏ đôi khi lặp mãi một câu: chặn ở đây thay vì chạy tới hết giờ chờ


class LocalLLMCancelled(Exception):
    is_cancellation = True  # run_in_background không ghi traceback lỗi cho trường hợp người dùng chủ động huỷ


def llm_dir() -> str:
    return os.path.join(RuntimePaths.detect().model_dir, "llm")


def model_path(model_id: str | None = None) -> str:
    return os.path.join(llm_dir(), get_model_spec(model_id)["filename"])


def server_path() -> str:
    return os.path.join(llm_dir(), "runtime", SERVER_EXE)


def _has_model(model_id: str | None = None) -> bool:
    spec = get_model_spec(model_id)
    p = model_path(spec["id"])
    return os.path.isfile(p) and os.path.getsize(p) == spec["size_bytes"]


def is_available(model_id: str | None = None) -> bool:
    return _has_model(model_id) and os.path.isfile(server_path())


def has_model_file(model_id: str | None = None) -> bool:
    """True nếu trên đĩa có tệp GGUF của model (hoặc file .part đang dở) có thể xoá để giải phóng dung lượng."""
    p = model_path(model_id)
    return os.path.isfile(p) or os.path.isfile(p + ".part")


def delete_model(model_id: str | None = None) -> bool:
    """Xóa cứng hoàn toàn tệp model LLM đang chọn (dọn runtime + thư mục rỗng nếu không còn model nào khác)."""
    from src.engines.model_manager import hard_delete_path

    spec = get_model_spec(model_id)
    if is_downloading():
        raise RuntimeError(f"{spec['label']} đang được tải, hãy huỷ tải trước khi xoá.")
    if _running_model_id == spec["id"] and _proc is not None and _proc.poll() is None:
        stop()

    base = llm_dir()
    p = model_path(spec["id"])
    removed = hard_delete_path(p)
    # Nếu không còn model GGUF nào khác trong thư mục llm/, dọn luôn runtime llama-server và thư mục llm/
    remaining_gguf = False
    if os.path.isdir(base):
        try:
            for entry in os.listdir(base):
                low = entry.lower()
                if low.endswith(".gguf") or low.endswith(".gguf.part"):
                    remaining_gguf = True
                    break
        except OSError:
            remaining_gguf = True
    if not remaining_gguf:
        runtime_dir = os.path.dirname(server_path())
        if os.path.exists(runtime_dir) or os.path.exists(runtime_dir + ".part"):
            hard_delete_path(runtime_dir)
            removed = True
        if os.path.isdir(base):
            try:
                if not os.listdir(base):
                    os.rmdir(base)
            except OSError:
                pass
    return removed


def missing_bytes(model_id: str | None = None) -> int:
    """Dung lượng còn phải tải (0 = đủ)."""
    spec = get_model_spec(model_id)
    return (0 if _has_model(spec["id"]) else spec["size_bytes"]) + (0 if os.path.isfile(server_path()) else RUNTIME_SIZE_BYTES)


# ------------------------------------------------------------------ Tải về
def _fetch(url: str, dst: str, size: int, sha256: str, on_bytes: Callable[[int], None],
           cancel_event: Optional[threading.Event]) -> None:
    """Tải vào .part, đúng SHA-256 mới đổi tên: tệp dở/hỏng không bao giờ được dùng."""
    import httpx

    tmp = dst + ".part"
    digest = hashlib.sha256()
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(1 << 20):
                    if cancel_event is not None and cancel_event.is_set():
                        raise LocalLLMCancelled()
                    f.write(chunk)
                    digest.update(chunk)
                    on_bytes(len(chunk))
        if os.path.getsize(tmp) != size or digest.hexdigest() != sha256:
            raise IOError(f"Tệp tải về không khớp mã kiểm tra: {os.path.basename(dst)}")
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _install_runtime(zip_path: str) -> None:
    """Giải nén vào thư mục tạm rồi đổi tên cả thư mục: không để lại bộ chạy thiếu DLL."""
    target = os.path.dirname(server_path())
    staging = target + ".part"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = os.path.basename(info.filename)  # bỏ đường dẫn trong gói: không ghi ra ngoài thư mục đích
            if not info.is_dir() and _RUNTIME_FILE_RE.match(name):
                with zf.open(info) as src, open(os.path.join(staging, name), "wb") as out:
                    shutil.copyfileobj(src, out)
    if not os.path.isfile(os.path.join(staging, SERVER_EXE)):
        raise IOError(f"Gói bộ chạy thiếu {SERVER_EXE}.")
    shutil.rmtree(target, ignore_errors=True)
    os.replace(staging, target)


_download_lock = threading.Lock()


def is_downloading() -> bool:
    return _download_lock.locked()


def download(on_progress: Optional[Callable[[float], None]] = None,
             cancel_event: Optional[threading.Event] = None,
             model_id: str | None = None) -> None:
    """Tải phần còn thiếu (model và/hoặc bộ chạy). Mỗi lúc chỉ một lượt: hai lượt cùng ghi một tệp .part sẽ hỏng tệp."""
    spec = get_model_spec(model_id)
    if not _download_lock.acquire(blocking=False):
        raise RuntimeError(f"{spec['label']} đang được tải.")
    try:
        if spec["id"] == DEFAULT_MODEL_ID:
            _download_missing(on_progress, cancel_event)
        else:
            _download_missing(on_progress, cancel_event, spec["id"])
    finally:
        _download_lock.release()


def _download_missing(on_progress: Optional[Callable[[float], None]], cancel_event: Optional[threading.Event],
                      model_id: str | None = None) -> None:
    spec = get_model_spec(model_id)
    total = missing_bytes(spec["id"])
    if not total:
        return
    os.makedirs(llm_dir(), exist_ok=True)
    if shutil.disk_usage(llm_dir()).free < total * 1.1:
        raise IOError(f"Ổ đĩa không đủ chỗ trống (cần khoảng {total * 1.1 / 1e9:.1f} GB).")
    done = 0

    def _on_bytes(n: int) -> None:
        nonlocal done
        done += n
        if on_progress:
            on_progress(min(1.0, done / total))

    if not os.path.isfile(server_path()):
        zip_path = os.path.join(llm_dir(), "runtime.zip")
        _fetch(RUNTIME_URL, zip_path, RUNTIME_SIZE_BYTES, RUNTIME_SHA256, _on_bytes, cancel_event)
        try:
            _install_runtime(zip_path)
        finally:
            os.remove(zip_path)
    if not _has_model(spec["id"]):
        _fetch(spec["url"], model_path(spec["id"]), spec["size_bytes"], spec["sha256"], _on_bytes, cancel_event)


# ------------------------------------------------------------------ Tiến trình llama-server
_lock = threading.Lock()
_stop_count = 0  # tăng mỗi lần stop(): luồng đang nạp model biết mình bị dừng, không phải model hỏng
_proc: Optional[subprocess.Popen] = None
_running_model_id: Optional[str] = None
_running_signature: Optional[tuple] = None
_endpoint: tuple[str, str] = ("", "")
_idle_timer: Optional[threading.Timer] = None
_keep_warm: bool = False  # True -> giữ tiến trình llama-server sống trong RAM tới khi tắt app hoặc người dùng tắt tuỳ chọn
_job_handle = None
_CREATE_NO_WINDOW = 0x08000000
_BELOW_NORMAL_PRIORITY = 0x00004000  # Model dùng gần hết CPU: nhường giao diện, phát video và chương trình khác


def _log_path() -> str:
    return os.path.join(tempfile.gettempdir(), "script_extractor_llm.log")


def _tie_to_app(proc: subprocess.Popen) -> None:
    """Gắn vào Job Object của app: app bị tắt ngang (crash, End task) thì Windows tự dọn tiến trình giữ 3,4 GB RAM."""
    global _job_handle
    if sys.platform != "win32":
        return

    class _Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]

    class _Extended(ctypes.Structure):
        _fields_ = [("Basic", _Basic), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    if _job_handle is None:
        handle = k32.CreateJobObjectW(None, None)
        info = _Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not handle or not k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            logger.warning("[LLM] Không tạo được Job Object; tiến trình chỉ được dọn khi app đóng bình thường.")
            return
        _job_handle = handle
    if not k32.AssignProcessToJobObject(_job_handle, int(proc._handle)):
        logger.warning(f"[LLM] Không gắn được tiến trình vào Job Object (mã {ctypes.get_last_error()}).")


def _has_discrete_gpu() -> bool:
    try:
        out = subprocess.run([server_path(), "--list-devices"], capture_output=True, timeout=30,
                             creationflags=_CREATE_NO_WINDOW).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return any(_DISCRETE_GPU_RE.search(line) for line in out.splitlines() if ":" in line)


def _thread_count() -> int:
    """
    Chừa 2 luồng cho giao diện. Đo trên i5-1135G7 (4 nhân/8 luồng), 3 vòng xen kẽ: 6 luồng viết 16,3 token/s, 4 luồng
    14,8, 8 luồng không hơn 6. Trần 8 vì khi đó tốc độ bị chặn bởi băng thông RAM chứ không phải số nhân.
    """
    return min(8, max(physical_cpu_cores(), logical_cpu_cores() - 2))


def _batch_thread_count() -> int:
    """Luồng đọc prompt/batch: tận dụng nhân logic để prefill nhanh hơn, giới hạn 16 để không nghẽn OS."""
    return min(16, max(_thread_count(), logical_cpu_cores()))


def get_runtime_options(overrides: dict | None = None) -> dict:
    """Đọc cấu hình runtime llama-server từ SystemSettings và chuẩn hoá giá trị an toàn."""
    from src.core.system_settings import DEFAULT_LOCAL_LLM_CONFIG, SystemSettingsManager

    raw: dict = dict(DEFAULT_LOCAL_LLM_CONFIG)
    try:
        mgr = SystemSettingsManager()
        saved = getattr(mgr.settings, "local_llm_config", None)
        if isinstance(saved, dict):
            raw = mgr._coerce("local_llm_config", saved)
    except Exception:
        pass
    if overrides:
        merged = dict(raw)
        merged.update(overrides)
        try:
            raw = SystemSettingsManager()._coerce("local_llm_config", merged)
        except Exception:
            raw = merged

    threads = int(raw.get("threads", 0) or 0)
    threads_batch = int(raw.get("threads_batch", 0) or 0)
    flash_attn = str(raw.get("flash_attn", "on") or "on")
    cache_k = str(raw.get("cache_type_k", "q8_0") or "q8_0")
    cache_v = str(raw.get("cache_type_v", "q8_0") or "q8_0")
    # llama.cpp yêu cầu Flash Attention bật khi lượng tử hoá V-cache
    if flash_attn == "off" and cache_v not in ("f16", "bf16", "f32"):
        cache_v = "f16"

    batch_size = int(raw.get("batch_size", 2048) or 2048)
    ubatch_size = min(batch_size, int(raw.get("ubatch_size", 512) or 512))
    return {
        "context_tokens": int(raw.get("context_tokens", CONTEXT_TOKENS) or CONTEXT_TOKENS),
        "max_reply_tokens": int(raw.get("max_reply_tokens", MAX_REPLY_TOKENS) or MAX_REPLY_TOKENS),
        "cache_type_k": cache_k,
        "cache_type_v": cache_v,
        "flash_attn": flash_attn,
        "threads": threads if threads > 0 else _thread_count(),
        "threads_batch": threads_batch if threads_batch > 0 else _batch_thread_count(),
        "batch_size": batch_size,
        "ubatch_size": ubatch_size,
        "gpu_mode": str(raw.get("gpu_mode", "auto") or "auto"),
    }


def build_server_command(port: int, key: str, use_gpu: bool, model_id: str | None = None,
                         runtime_opts: dict | None = None) -> list[str]:
    """Tạo danh sách tham số dòng lệnh cho llama-server với KV cache, Flash Attention, luồng và context tối ưu."""
    opts = runtime_opts if runtime_opts is not None else get_runtime_options()
    cmd = [
        server_path(),
        "-m", model_path(model_id),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--api-key", key,
        "-c", str(opts["context_tokens"]),
        "-n", str(opts["max_reply_tokens"]),
        "-np", "1",
        "-t", str(opts["threads"]),
        "-tb", str(opts["threads_batch"]),
        "-b", str(opts["batch_size"]),
        "-ub", str(opts["ubatch_size"]),
        "-fa", str(opts["flash_attn"]),
        "-ctk", str(opts["cache_type_k"]),
        "-ctv", str(opts["cache_type_v"]),
        # Giới hạn 256 MB cho prompt cache: giữ nguyên KV cache của system_prompt giữa các batch mà không phình RAM
        "--cache-ram", "256", "--ctx-checkpoints", "0", "--no-ui", "--jinja",
        # Gemma 4 / Qwen 3.5 mặc định viết ra cả phần suy nghĩ: chậm gấp nhiều lần và lẫn vào bản dịch
        "--chat-template-kwargs", '{"enable_thinking":false}',
    ]
    cmd += ["-ngl", "99"] if use_gpu else ["-ngl", "0", "--device", "none"]
    return cmd


def _spawn(use_gpu: bool, model_id: str | None = None,
           runtime_opts: dict | None = None) -> tuple[subprocess.Popen, str, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Khóa ngẫu nhiên: trang web/chương trình khác trên máy không gọi ké được máy chủ nội bộ này
    key = secrets.token_hex(16)
    cmd = build_server_command(port, key, use_gpu, model_id=model_id, runtime_opts=runtime_opts)
    with open(_log_path(), "wb") as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=_CREATE_NO_WINDOW | _BELOW_NORMAL_PRIORITY)
    _tie_to_app(proc)
    return proc, f"http://127.0.0.1:{port}", key


def _wait_ready(proc: subprocess.Popen, root: str) -> bool:
    import httpx

    deadline = time.monotonic() + START_TIMEOUT_SEC
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            if httpx.get(f"{root}/health", timeout=2.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return False


def set_idle_keep_alive(keep_warm: bool) -> None:
    """Bật/tắt chế độ giữ model sẵn trong RAM (không tự tắt sau 5 phút rảnh khi app đang mở)."""
    global _keep_warm, _idle_timer
    with _lock:
        _keep_warm = bool(keep_warm)
        if _keep_warm:
            if _idle_timer is not None:
                _idle_timer.cancel()
                _idle_timer = None
        elif _proc is not None and _proc.poll() is None:
            if _idle_timer is not None:
                _idle_timer.cancel()
            _idle_timer = threading.Timer(IDLE_STOP_SEC, stop)
            _idle_timer.daemon = True
            _idle_timer.start()


def prewarm_async(model_id: str | None = None, on_done: Optional[Callable[[bool], None]] = None) -> bool:
    """Âm thầm nạp sẵn model vào RAM trên luồng nền nếu đã tải đủ tệp; trả True nếu bắt đầu hoặc đã sẵn sàng."""
    target_id = resolve_model_id(model_id)
    need = missing_bytes() if target_id == DEFAULT_MODEL_ID else missing_bytes(target_id)
    if need > 0 or is_downloading():
        return False

    def _bg() -> None:
        ok = False
        try:
            if target_id == DEFAULT_MODEL_ID:
                ensure_running()
            else:
                ensure_running(target_id)
            ok = True
        except Exception as ex:
            logger.debug(f"[LLM] Bỏ qua kích hoạt sẵn model ({target_id}): {ex}")
        if on_done is not None:
            try:
                on_done(ok)
            except Exception:
                pass

    threading.Thread(target=_bg, name="local-llm-prewarm", daemon=True).start()
    return True


def ensure_running(model_id: str | None = None) -> tuple[str, str]:
    """Bật model nếu chưa chạy; trả (base_url, api_key). Chặn vài giây tới vài chục giây: chỉ gọi ngoài luồng giao diện."""
    global _proc, _running_model_id, _running_signature, _endpoint, _idle_timer
    with _lock:
        if _idle_timer is not None:
            _idle_timer.cancel()
            _idle_timer = None
        target_id = resolve_model_id(model_id) if model_id is not None else (_running_model_id or DEFAULT_MODEL_ID)
        opts = get_runtime_options()
        sig = (target_id, tuple(sorted(opts.items())))
        if _proc is not None and _proc.poll() is None and (
            _running_model_id not in (None, target_id) or _running_signature not in (None, sig)
        ):
            stop()
        if _proc is None or _proc.poll() is not None:
            _start(target_id, opts)
        if not _keep_warm:
            _idle_timer = threading.Timer(IDLE_STOP_SEC, stop)
            _idle_timer.daemon = True
            _idle_timer.start()
        return _endpoint


def _start(model_id: str | None = None, runtime_opts: dict | None = None) -> None:
    """Gọi khi đang giữ _lock. Có GPU rời thì thử GPU trước, không được (driver cũ, thiếu VRAM) thì lùi về CPU."""
    global _proc, _running_model_id, _running_signature, _endpoint
    spec = get_model_spec(model_id)
    opts = runtime_opts if runtime_opts is not None else get_runtime_options()
    avail = is_available() if spec["id"] == DEFAULT_MODEL_ID else is_available(spec["id"])
    if not avail:
        raise RuntimeError(f"Chưa cài model tích hợp ({spec['label']}). Vào Cài đặt ▸ Cấu hình AI ▸ LLM, nhóm Dịch phụ đề để tải.")
    stop_seen = _stop_count
    gpu_mode = opts.get("gpu_mode", "auto")
    if gpu_mode == "cpu":
        device_plan: tuple[bool, ...] = (False,)
    elif gpu_mode == "gpu":
        device_plan = (True, False)
    else:
        device_plan = (True, False) if _has_discrete_gpu() else (False,)
    for use_gpu in device_plan:
        device = "GPU" if use_gpu else "CPU"
        t0 = time.monotonic()
        _proc, root, key = _spawn(use_gpu) if spec["id"] == DEFAULT_MODEL_ID else _spawn(use_gpu, spec["id"])
        ready = _stop_count == stop_seen and _wait_ready(_proc, root)
        if ready:
            _endpoint = (f"{root}/v1", key)
            _running_model_id = spec["id"]
            _running_signature = (spec["id"], tuple(sorted(opts.items())))
            logger.info(
                f"[LLM] {spec['label']} sẵn sàng trên {device} sau {time.monotonic() - t0:.1f}s "
                f"(ctx={opts['context_tokens']}, ctk={opts['cache_type_k']}, ctv={opts['cache_type_v']}, "
                f"fa={opts['flash_attn']}, t={opts['threads']}/{opts['threads_batch']})"
            )
            return
        _proc.kill()
        _proc.wait()
        if _stop_count != stop_seen:
            raise LocalLLMCancelled("Đã dừng model tích hợp.")
        logger.warning(f"[LLM] {spec['label']} không khởi động được trên {device} (xem {_log_path()})")
    raise RuntimeError(f"Không khởi động được {spec['label']}. Máy cần khoảng 4 GB RAM trống.")


def stop() -> None:
    """Tắt model, trả RAM/VRAM. Không lấy _lock: luồng giao diện gọi lúc đóng app, không được chờ model nạp xong."""
    global _stop_count, _running_model_id, _running_signature, _idle_timer
    _stop_count += 1
    _running_model_id = None
    _running_signature = None
    timer = _idle_timer
    _idle_timer = None
    if timer is not None:
        timer.cancel()
    proc = _proc
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait()


atexit.register(stop)
