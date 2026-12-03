# -*- coding: utf-8 -*-
"""Headless entry point for frozen cli-anything-script-extractor.exe."""
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

if getattr(sys, "frozen", False):
    internal_dir = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    for sub in ("", "av.libs", "ctranslate2", "onnxruntime/capi", "numpy.libs"):
        dll_dir = os.path.join(internal_dir, sub) if sub else internal_dir
        if os.path.isdir(dll_dir) and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(dll_dir)
            except OSError:
                pass
    exe_dir = os.path.dirname(sys.executable)
    app_dir = os.path.join(exe_dir, "app")
    harness_dir = os.path.join(app_dir, "agent-harness")
    if os.path.isdir(os.path.join(app_dir, "src")) and app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    if os.path.isdir(harness_dir) and harness_dir not in sys.path:
        sys.path.insert(0, harness_dir)
else:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    harness_dir = os.path.join(base_dir, "agent-harness")
    for p in (base_dir, harness_dir):
        if p not in sys.path:
            sys.path.insert(0, p)

from cli_anything.script_extractor.script_extractor_cli import main

if __name__ == "__main__":
    main()
