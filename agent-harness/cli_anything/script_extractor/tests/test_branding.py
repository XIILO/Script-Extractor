# -*- coding: utf-8 -*-
"""Tên hiển thị sản phẩm: Alpha Minus One (đổi tên từ Script Extractor Studio)."""
from __future__ import annotations


def test_app_title_is_alpha_minus_one():
    from src.ui.main_window import APP_TITLE

    assert APP_TITLE == "Alpha Minus One"


def test_project_dialog_filter_uses_new_brand():
    from src.services.project_service import PROJECT_EXT, PROJECT_FILTER

    assert PROJECT_EXT == ".sesproj"
    assert "Alpha Minus One" in PROJECT_FILTER
    assert "Script Extractor" not in PROJECT_FILTER
