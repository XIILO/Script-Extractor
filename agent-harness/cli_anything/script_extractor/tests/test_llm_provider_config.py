# -*- coding: utf-8 -*-
import json
import os

import pytest


def _config_path(base) -> str:
    return os.path.join(str(base), "config", "ai_chat_api.json")


def _write_llm_config(base, payload) -> str:
    path = _config_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def test_provider_presets_cover_api_key_and_self_host():
    from src.services.llm_api_service import LLM_PROVIDERS

    by_id = {preset["id"]: preset for preset in LLM_PROVIDERS}
    assert {"openai", "openrouter", "deepseek", "groq", "ollama", "lm_studio", "custom"} <= set(by_id)
    assert by_id["openai"]["requires_key"] is True
    assert by_id["openrouter"]["requires_key"] is True
    assert by_id["ollama"]["requires_key"] is False
    assert by_id["lm_studio"]["requires_key"] is False
    assert by_id["ollama"]["is_local"] is True
    assert by_id["openai"]["is_local"] is False


def test_legacy_config_without_provider_infers_provider(tmp_path):
    from src.services.llm_api_service import LLMAPIService

    _write_llm_config(tmp_path, {
        "base_url": "http://localhost:11434/v1",
        "model_name": "llama3.1",
        "api_key": "",
    })
    cfg = LLMAPIService.load_llm_config(str(tmp_path))
    assert cfg["provider"] == "ollama"
    assert cfg["base_url"] == "http://localhost:11434/v1"
    assert cfg["model_name"] == "llama3.1"
    assert cfg["api_key"] == ""

    missing = LLMAPIService.load_llm_config(str(tmp_path / "missing"))
    assert missing["provider"] == "lm_studio"
    assert missing["base_url"].startswith("http://localhost:1234")


def test_save_llm_config_is_atomic_and_preserves_unknown_keys(tmp_path):
    from src.services.llm_api_service import LLMAPIService

    path = _write_llm_config(tmp_path, {
        "base_url": "https://api.openai.com/v1",
        "model_name": "old",
        "api_key": "old",
        "provider": "openai",
        "custom_meta": "keep",
    })
    saved = LLMAPIService.save_llm_config(
        str(tmp_path),
        provider_id="openrouter",
        base_url="https://openrouter.ai/api/v1",
        model_name="openai/gpt-4o-mini",
        api_key="test-api-key",
    )
    data = _read_json(path)
    assert saved["provider"] == "openrouter"
    assert data["provider"] == "openrouter"
    assert data["custom_meta"] == "keep"
    assert not [name for name in os.listdir(os.path.dirname(path)) if name.endswith(".tmp")]


def test_cloud_provider_requires_api_key_but_self_host_allows_empty(tmp_path):
    from src.services.llm_api_service import LLMAPIService

    with pytest.raises(ValueError):
        LLMAPIService.save_llm_config(
            str(tmp_path),
            provider_id="openai",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
            api_key="",
        )
    saved = LLMAPIService.save_llm_config(
        str(tmp_path),
        provider_id="ollama",
        base_url="http://localhost:11434/v1",
        model_name="llama3.1",
        api_key="",
    )
    assert saved["provider"] == "ollama"
    assert saved["api_key"] == ""


def test_llm_config_handles_unicode_space_path_and_malformed_file(tmp_path):
    from src.services.llm_api_service import LLMAPIService

    base = tmp_path / "Cấu hình AI - có dấu và khoảng trắng"
    saved = LLMAPIService.save_llm_config(
        str(base),
        provider_id="openai",
        base_url="https://api.openai.com/v1",
        model_name="gpt-4o-mini",
        api_key="test-key",
    )
    assert saved["provider"] == "openai"
    assert (base / "config" / "ai_chat_api.json").is_file()
    loaded = LLMAPIService.load_llm_config(str(base))
    assert loaded["base_url"] == "https://api.openai.com/v1"
    assert loaded["api_key"] == "test-key"

    bad_base = tmp_path / "bad config"
    (bad_base / "config").mkdir(parents=True)
    (bad_base / "config" / "ai_chat_api.json").write_text("{not json", encoding="utf-8")
    fallback = LLMAPIService.load_llm_config(str(bad_base))
    assert fallback["provider"] == "lm_studio"
    assert fallback["base_url"].startswith("http://localhost:1234")


def test_ai_chat_vm_loads_and_saves_shared_llm_config(tmp_path):
    from src.ui.viewmodels.ai_chat_vm import AIChatViewModel

    path = _write_llm_config(tmp_path, {
        "base_url": "https://api.openai.com/v1",
        "model_name": "gpt-4o-mini",
        "api_key": "test-old-key",
    })
    vm = AIChatViewModel(base_dir=str(tmp_path))
    seen = []
    vm.config_loaded.connect(lambda *args: seen.append(args))
    vm.load_api_config()
    assert seen and seen[-1] == ("https://api.openai.com/v1", "gpt-4o-mini", "test-old-key")

    assert vm.save_api_config("https://api.openai.com/v1", "gpt-4o-mini", "test-new-key") is True
    data = _read_json(path)
    assert data["provider"] == "openai"
    assert data["api_key"] == "test-new-key"

    assert vm.save_api_config("http://localhost:11434/v1", "llama3.1", "") is True
    data = _read_json(path)
    assert data["provider"] == "ollama"
    assert data["api_key"] == ""


def test_ai_chat_panel_reloads_config_after_settings_save(tmp_path):
    from src.ui.panels.ai_chat_panel import AIChatPanel

    _write_llm_config(tmp_path, {
        "base_url": "https://api.openai.com/v1",
        "model_name": "gpt-4o-mini",
        "api_key": "test-old-key",
    })
    panel = AIChatPanel(base_dir=str(tmp_path))
    assert panel.entry_base_url.text() == "https://api.openai.com/v1"
    assert panel.entry_model_name.text() == "gpt-4o-mini"
    assert panel.entry_api_key.text() == "test-old-key"

    _write_llm_config(tmp_path, {
        "provider": "ollama",
        "base_url": "http://localhost:11434/v1",
        "model_name": "llama3.1",
        "api_key": "",
    })
    panel.reload_api_config()
    assert panel.entry_base_url.text() == "http://localhost:11434/v1"
    assert panel.entry_model_name.text() == "llama3.1"
    assert panel.entry_api_key.text() == ""


def test_ai_settings_page_exposes_llm_provider_controls(tmp_path):
    from PySide6.QtWidgets import QApplication

    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog

    app = QApplication.instance() or QApplication([])
    path = _write_llm_config(tmp_path, {
        "base_url": "http://localhost:1234/v1",
        "model_name": "local-model",
        "api_key": "lm-studio",
    })
    before = _read_json(path)
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
    try:
        assert dlg.ai_type_stack.count() == 2
        assert [dlg.seg_ai_type.group.button(i).text() for i in range(2)] == [
            "Whisper (nhận dạng)",
            "LLM / Trợ lý",
        ]
        assert dlg.cmb_llm_provider.findData("openai") >= 0
        assert dlg.cmb_llm_provider.findData("ollama") >= 0
        assert dlg.cmb_llm_provider.currentData() == "lm_studio"

        dlg.txt_llm_api_key.setText("old-provider-key")
        dlg.cmb_llm_provider.setCurrentIndex(dlg.cmb_llm_provider.findData("openai"))
        app.processEvents()
        assert dlg.txt_llm_base_url.text() == "https://api.openai.com/v1"
        assert dlg.txt_llm_model.text() == "gpt-4o-mini"
        assert dlg.txt_llm_api_key.text() == ""

        assert dlg._save_llm_config() is False
        assert _read_json(path) == before
        assert not dlg.lbl_llm_status.isHidden()

        dlg.txt_llm_api_key.setText("test-ui-key")
        assert dlg._save_llm_config() is True
        data = _read_json(path)
        assert data["provider"] == "openai"
        assert data["base_url"] == "https://api.openai.com/v1"
        assert data["model_name"] == "gpt-4o-mini"
        assert data["api_key"] == "test-ui-key"

        dlg._switch_ai_type(1)
        assert dlg.ai_type_stack.currentIndex() == 1
        assert dlg._model_dir_card.isHidden()
        dlg._switch_ai_type(0)
        assert dlg.ai_type_stack.currentIndex() == 0
        assert not dlg._model_dir_card.isHidden()
    finally:
        dlg.close()
        dlg.deleteLater()
