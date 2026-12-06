# -*- coding: utf-8 -*-
"""Headless CLI-Anything harness for Script Extractor Studio."""
from __future__ import annotations


def _detect_version() -> str:
    try:
        from cli_anything.script_extractor.utils.backend import ensure_project_env
        ensure_project_env()
        from src.core.version import APP_VERSION
        return str(APP_VERSION)
    except Exception:
        return "2.1.65"


__version__ = _detect_version()
