# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

# 1. CHỈ thu thập assets nội bộ của faster_whisper và src/fonts
# (Tuyệt đối KHÔNG đưa 'assets' và 'templates' vào đây vì Bước 3 sẽ copy ra ngoài dist, tránh nhân đôi 287MB!)
datas = collect_data_files('faster_whisper')
for static_dir in ['src/fonts']:
    dir_path = os.path.join(os.path.abspath(SPECPATH), os.path.normpath(static_dir))
    if os.path.exists(dir_path):
        datas.append((dir_path, static_dir))

hidden_imports = [
    'ctranslate2',
    'faster_whisper',
    'tokenizers',
    'onnxruntime',
    'av',
    'numpy',
    'httpx',
    'psutil',
    'PIL',
    'jinja2',
    'PySide6.QtOpenGLWidgets',
    'src.core.version',
    'src.services.updater_service',
    'src.engines.ort_providers',
    'src.engines.ctc_aligner',
    'src.processors.punctuation',
    'src.processors.marker_ai_fixer',
]

# 2. CHỈ LỌC BINARY CỦA NVIDIA (Không quét ctranslate2, onnxruntime, av để tránh nhân đôi DLL 71.5MB)
# CTranslate2 4.8.0 chỉ cần cuBLAS (cublas64 & cublasLt64) để chạy Whisper trên GPU.
binaries = []
site_packages_dirs = [p for p in sys.path if 'site-packages' in p.lower() or 'dist-packages' in p.lower()]

ALLOWED_NVIDIA_PREFIXES = ('cublas64', 'cublaslt64')

for sp in site_packages_dirs:
    nvidia_dir = os.path.join(sp, 'nvidia')
    if os.path.isdir(nvidia_dir):
        for root, _, files in os.walk(nvidia_dir):
            for f in files:
                fl = f.lower()
                if fl.endswith('.dll') and any(fl.startswith(pref) for pref in ALLOWED_NVIDIA_PREFIXES):
                    binaries.append((os.path.join(root, f), '.'))

# 3. LOẠI TRỪ CÁC GÓI NẶNG & RÁC KHÔNG DÙNG
safe_excluded_modules = [
    'cv2', 'opencv', 'opencv-python',
    'torch', 'torchvision', 'torchaudio', 'transformers', 'tensorboard',
    'matplotlib', 'scipy', 'pandas', 'bokeh', 'sympy', 'networkx', 'numba', 'llvmlite',
    'IPython', 'jupyter', 'notebook',
    'PyQt5', 'PyQt6', 'tkinter',
    'pip', 'setuptools', 'wheel', 'pefile', 'pyinstaller',
    'unittest', 'pydoc', 'hf_xet',
    'pyarrow', 'polars', 'triton', 'xformers'
]

for p in ['WebEngine', '3D', 'Qml', 'Quick', 'Pdf', 'VirtualKeyboard', 'Sensors', 'Positioning', 'Bluetooth', 'Nfc', 'Test', 'Sql', 'NetworkAuth', 'Designer', 'WebChannel', 'WebSockets', 'TextToSpeech']:
    safe_excluded_modules.extend([f'PySide6.Qt{p}', f'PySide6.Qt{p}Core', f'PySide6.Qt{p}Widgets'])

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=safe_excluded_modules,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

cli_hidden_imports = [
    'click',
    'prompt_toolkit',
    'cli_anything.script_extractor',
    'cli_anything.script_extractor.script_extractor_cli',
    'cli_anything.script_extractor.core.session',
    'cli_anything.script_extractor.core.project',
    'cli_anything.script_extractor.core.timeline',
    'cli_anything.script_extractor.core.subtitle',
    'cli_anything.script_extractor.utils.backend',
    'cli_anything.script_extractor.utils.repl_skin',
] + hidden_imports

a_cli = Analysis(
    ['cli_main.py'],
    pathex=[os.path.abspath(SPECPATH), os.path.join(os.path.abspath(SPECPATH), 'agent-harness')],
    binaries=binaries,
    datas=[],
    hiddenimports=cli_hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=safe_excluded_modules + ['PySide6', 'shiboken6'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# 4. CHỐT CHẶN BẢO VỆ CUỐI CÙNG TRONG RAM (Loại bỏ DLL trùng lặp & Binary thừa)
print("\n[*] KÍCH HOẠT BỘ LỌC BINARY TINH GỌN (ULTRA-LEAN BUILD GATEWAY)...")

# LƯU Ý QUAN TRỌNG: TUYỆT ĐỐI KHÔNG xóa bất kỳ DLL nào trong 'av.libs' (như libx265) 
# vì avcodec-62.dll bị liên kết cứng (hard-linked) với toàn bộ DLL trong av.libs!
fat_dll_patterns = [
    'cudnn', 'nvrtc', 'nvjitlink', 'cufft', 'curand', 'cusolver', 'nvjpeg', 'npp',
    'opengl32sw', 'opencv', 'hf_xet', '_avif'
]

for p in ['webengine', 'qml', 'quick', '3d', 'pdf', 'nfc', 'bluetooth', 'charts', 'spatial', 'sql', 'test', 'designer']:
    fat_dll_patterns.append(f'qt6{p}')

def _filter_lean_binaries(bin_toc):
    out = []
    seen_nvidia_dlls = set()
    for dest_name, src_path, bin_type in bin_toc:
        dest_lower = dest_name.lower().replace('\\', '/')
        base_name = os.path.basename(dest_lower)

        # Bảo vệ tuyệt đối toàn bộ thư mục av.libs để PyAV không bao giờ lỗi _core
        if dest_lower.startswith('av.libs/'):
            out.append((dest_name, src_path, bin_type))
            continue

        if any(x in dest_lower for x in fat_dll_patterns):
            continue
        # Chặn FFmpeg bản trùng của PySide6 (vì QtMultimedia trên Windows dùng windowsmediaplugin.dll)
        if dest_lower.startswith('pyside6/') and any(k in base_name for k in ('avcodec-', 'avformat-', 'avutil-', 'swresample-', 'swscale-')):
            continue
        # Chống nhân đôi cublas trong thư mục con nvidia/
        if base_name.startswith(('cublas64', 'cublaslt64')):
            if base_name in seen_nvidia_dlls:
                continue
            seen_nvidia_dlls.add(base_name)
            dest_name = base_name  # Ép nằm thẳng ở gốc _internal

        out.append((dest_name, src_path, bin_type))
    return out

a.binaries = _filter_lean_binaries(a.binaries)
a_cli.binaries = _filter_lean_binaries(a_cli.binaries)
a.datas = [d for d in a.datas if not d[1].lower().endswith(('.lib', '.a', '.pdb', '.h', '.cpp', '.c'))]
a_cli.datas = [d for d in a_cli.datas if not d[1].lower().endswith(('.lib', '.a', '.pdb', '.h', '.cpp', '.c'))]

def _dedup_toc(toc_a, toc_b):
    seen = set()
    merged = []
    for item in toc_a + toc_b:
        key = item[0].lower().replace('\\', '/')
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged

combined_binaries = _dedup_toc(a.binaries, a_cli.binaries)
combined_datas = _dedup_toc(a.datas, a_cli.datas)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher, optimize=2)
pyz_cli = PYZ(a_cli.pure, a_cli.zipped_data, cipher=block_cipher, optimize=2)
icon_path = os.path.join(os.path.abspath(SPECPATH), 'config', 'app_icon.ico')

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Script Extractor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon_path if os.path.exists(icon_path) else None
)

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name='cli-anything-script-extractor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=icon_path if os.path.exists(icon_path) else None
)

coll = COLLECT(
    exe,
    exe_cli,
    combined_binaries,
    a.zipfiles,
    a_cli.zipfiles,
    combined_datas,
    strip=False,
    upx=False,
    name='Script Extractor'
)