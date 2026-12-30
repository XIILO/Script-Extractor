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
        assert dlg.ai_type_stack.count() == 5
        assert [dlg.seg_ai_type.group.button(i).text() for i in range(5)] == [
            "Nhận dạng (STT)",
            "Lọc thoại (VAD)",
            "Căn chỉnh (MMS)",
            "LLM / Trợ lý",
            "Giọng đọc (TTS)",
        ]
        assert not hasattr(dlg, "txt_model_dir")
        assert not hasattr(dlg, "_model_dir_card")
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

        dlg._switch_ai_type(3)
        assert dlg.ai_type_stack.currentIndex() == 3
        dlg._switch_ai_type(1)
        assert dlg.ai_type_stack.currentIndex() == 1
        assert hasattr(dlg, "cmb_ai_vad_model") and hasattr(dlg, "btn_ai_vad_download")
        dlg._switch_ai_type(2)
        assert dlg.ai_type_stack.currentIndex() == 2
        assert hasattr(dlg, "cmb_ai_aligner_model") and hasattr(dlg, "btn_ai_aligner_download")
        dlg._switch_ai_type(0)
        assert dlg.ai_type_stack.currentIndex() == 0
    finally:
        dlg.close()
        dlg.deleteLater()


# ---------------------------------------------------------------------------
# Model tích hợp sẵn (src/services/local_llm.py) và Dịch phụ đề
# ---------------------------------------------------------------------------
def _echo_translator(prompts, skip=()):
    """LLM giả: dịch 'câu' thành 'EN câu', kèm lời dẫn như model thật; bỏ sót các câu trong `skip` khi dịch theo cụm."""
    def ask(prompt):
        prompts.append(prompt)
        lines = prompt.split("Cần dịch:\n")[1].splitlines()
        out = ["Đây là bản dịch:"]
        for line in lines:
            num, text = line.split(". ", 1)
            if text not in skip or (len(lines) == 1 and skip[text] == "retry"):
                out.append(f"{num}. EN {text}")
        return "\n".join(out)
    return ask


def test_translate_keeps_count_retries_missing_and_reports_failures():
    from src.processors.subtitle_translator import BATCH_SIZE, translate_texts

    texts = [f"câu {i}" for i in range(BATCH_SIZE + 3)]
    texts[2] = "dòng một\ndòng hai"
    texts[5] = "   "
    prompts, seen = [], []
    ask = _echo_translator(prompts, {"câu 3": "retry", "câu 7": "never"})
    result = translate_texts(texts, "Tiếng Anh", ask, lambda done, total: seen.append((done, total)))

    assert len(result.texts) == len(texts)
    assert result.texts[0] == "EN câu 0" and result.texts[-1] == f"EN câu {BATCH_SIZE + 2}"
    assert result.texts[2].count("\n") == 1  # câu gốc 2 dòng -> bản dịch 2 dòng
    assert result.texts[3] == "EN câu 3"      # thiếu trong cụm, hỏi lại thì được
    assert result.texts[5] == "   "           # câu trống không gửi đi
    assert result.failed == [7] and result.texts[7] == "câu 7"  # vẫn thiếu: giữ chữ gốc và báo
    assert seen[-1] == (len(texts) - 1, len(texts) - 1)
    assert "KHÔNG dịch" not in prompts[0] and "KHÔNG dịch" in prompts[-1]  # cụm sau có ngữ cảnh câu trước


def test_translate_stops_when_cancelled():
    import threading

    from src.processors.subtitle_translator import TranslationCancelled, translate_texts

    cancel = threading.Event()

    def ask(_prompt):
        cancel.set()
        return "1. x"

    with pytest.raises(TranslationCancelled):
        translate_texts(["a"], "Tiếng Anh", ask, cancel_event=cancel)

    def broken(_prompt):
        raise RuntimeError("đứt kết nối")

    with pytest.raises(TranslationCancelled):  # hủy làm đứt kết nối: vẫn là hủy
        cancel.clear()
        translate_texts(["a"], "Tiếng Anh", lambda p: (cancel.set(), broken(p)), cancel_event=cancel)
    with pytest.raises(RuntimeError, match="đứt kết nối"):  # không hủy: lỗi thật phải được báo
        translate_texts(["a"], "Tiếng Anh", broken, cancel_event=threading.Event())


def test_translate_refuses_result_without_any_translation():
    from src.processors.subtitle_translator import translate_texts

    with pytest.raises(RuntimeError):
        translate_texts(["a", "b"], "Tiếng Anh", lambda _p: "Xin lỗi, tôi không làm được.")
    assert translate_texts([], "Tiếng Anh", lambda _p: "").texts == []


def test_builtin_provider_resolves_only_its_own_address(monkeypatch):
    from src.services import local_llm
    from src.services.llm_api_service import BUILTIN_BASE_URL, BUILTIN_PROVIDER_ID, LLMAPIService

    monkeypatch.setattr(local_llm, "ensure_running", lambda: ("http://127.0.0.1:5/v1", "khoa"))
    assert LLMAPIService._resolve_endpoint(BUILTIN_BASE_URL, "") == ("http://127.0.0.1:5/v1", "khoa")
    assert LLMAPIService._resolve_endpoint("http://localhost:1234/v1", "k") == ("http://localhost:1234/v1", "k")
    assert LLMAPIService.infer_llm_provider_id(BUILTIN_BASE_URL) == BUILTIN_PROVIDER_ID


def test_local_llm_uses_only_discrete_gpu():
    from src.services.local_llm import _DISCRETE_GPU_RE

    for name in ("NVIDIA GeForce RTX 3060", "AMD Radeon RX 6600", "AMD Radeon(TM) RX 7600", "Intel(R) Arc(TM) A770 Graphics"):
        assert _DISCRETE_GPU_RE.search(name), name
    for name in ("Intel(R) Iris(R) Xe Graphics", "Intel(R) UHD Graphics 770", "AMD Radeon(TM) Graphics"):
        assert not _DISCRETE_GPU_RE.search(name), name


def test_local_llm_download_rejects_corrupt_file_and_installs_only_runtime(tmp_path, monkeypatch):
    import contextlib
    import hashlib
    import io
    import zipfile

    import httpx
    from src.services import local_llm

    root = tmp_path / "thư mục model"
    monkeypatch.setattr(local_llm, "llm_dir", lambda: str(root))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in ("llama-server.exe", "ggml-cpu-x64.dll", "llama.dll", "llama-bench.exe", "ggml-rpc.dll", "../llama-common.dll"):
            zf.writestr(name, b"x")
    served = {local_llm.RUNTIME_URL: buf.getvalue(), local_llm.MODEL_URL: b"model"}
    monkeypatch.setattr(local_llm, "RUNTIME_SIZE_BYTES", len(buf.getvalue()))
    monkeypatch.setattr(local_llm, "RUNTIME_SHA256", hashlib.sha256(buf.getvalue()).hexdigest())
    monkeypatch.setattr(local_llm, "MODEL_SIZE_BYTES", 5)

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            pass

        def iter_bytes(self, _n):
            yield self._data

    monkeypatch.setattr(httpx, "stream", lambda _m, url, **_k: contextlib.nullcontext(_Resp(served[url])))

    with pytest.raises(IOError):  # SHA-256 của model giả không khớp
        local_llm.download()
    assert sorted(os.listdir(root / "runtime")) == ["ggml-cpu-x64.dll", "llama-common.dll", "llama-server.exe", "llama.dll"]
    assert os.listdir(root) == ["runtime"] and not local_llm.is_available()  # không để lại tệp dở

    monkeypatch.setattr(local_llm, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest())
    seen = []
    local_llm.download(seen.append)
    assert local_llm.is_available() and local_llm.missing_bytes() == 0 and seen[-1] == 1.0


def test_translate_command_writes_new_file_with_original_timing(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QWidget
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components import translate_controller as tc

    app = QApplication.instance() or QApplication([])
    src, dst = tmp_path / "bài 1.srt", tmp_path / "bài 1.en.srt"
    src.write_text("gốc", encoding="utf-8")
    win = QWidget()
    blocks = [SubtitleBlock("00:00:01,000", "00:00:02,500", "xin chào"), SubtitleBlock("00:00:03,000", "00:00:04,000", "tạm biệt")]
    win.script_editor_panel = SimpleNamespace(
        vm=SimpleNamespace(blocks=blocks, current_file_path=str(src)), commit_pending_edits=lambda: None)
    asked = []

    def _save_dialog(_parent, _title, suggested, _filter):
        asked.append(suggested)
        return str(dst), ""

    monkeypatch.setattr(SystemSettingsManager(), "settings", SystemSettings(translate_output="srt"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", _save_dialog)
    monkeypatch.setattr(local_llm, "missing_bytes", lambda: 0)
    monkeypatch.setattr(local_llm, "ensure_running", lambda: ("http://127.0.0.1:5/v1", "k"))
    echo = _echo_translator([])
    monkeypatch.setattr(LLMAPIService, "fetch_ai_sync", staticmethod(lambda _b, _k, _m, _s, prompt, **_kw: echo(prompt)))

    ctl = tc.TranslateController(win)
    ctl.start()
    loop = QEventLoop()
    poll = QTimer()
    poll.timeout.connect(lambda: None if ctl.is_busy else loop.quit())
    poll.start(20)
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    poll.stop()

    assert not ctl.is_busy
    assert os.path.normpath(asked[0]) == str(dst)  # gợi ý tên mới, không phải tệp gốc
    assert dst.read_text(encoding="utf-8").split() == (
        "1 00:00:01,000 --> 00:00:02,500 EN xin chào 2 00:00:03,000 --> 00:00:04,000 EN tạm biệt").split()
    assert src.read_text(encoding="utf-8") == "gốc"
    win.deleteLater()
    app.processEvents()


def test_local_llm_stop_interrupts_loading_without_waiting(monkeypatch):
    """Đóng app khi model đang nạp: stop() phải trả về ngay và luồng nạp phải báo đã huỷ, không thử lại bằng CPU."""
    import subprocess
    import sys
    import threading
    import time

    from src.services import local_llm

    spawned = []

    def _spawn(use_gpu):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        spawned.append(proc)
        return proc, "http://127.0.0.1:9", "k"

    monkeypatch.setattr(local_llm, "_proc", None)
    monkeypatch.setattr(local_llm, "is_available", lambda: True)
    monkeypatch.setattr(local_llm, "_has_discrete_gpu", lambda: True)
    monkeypatch.setattr(local_llm, "_spawn", _spawn)
    errors = []

    def _run():
        try:
            local_llm.ensure_running()
        except Exception as ex:
            errors.append(ex)

    worker = threading.Thread(target=_run)
    worker.start()
    deadline = time.monotonic() + 10
    while not spawned and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    t0 = time.monotonic()
    local_llm.stop()
    assert time.monotonic() - t0 < 2.0
    worker.join(10)
    assert not worker.is_alive()
    assert len(spawned) == 1 and spawned[0].poll() is not None
    assert getattr(errors[0], "is_cancellation", False)


def test_translate_selected_blocks_replaces_text_in_one_undo_step(monkeypatch):
    """Menu chuột phải: chỉ các khối đang chọn đổi chữ, mốc giữ nguyên, khối khoá bỏ qua, hoàn tác một lần là về như cũ."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import TranslationResult
    from src.ui.components import translate_controller as tc
    from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

    app = QApplication.instance() or QApplication([])
    vm = ScriptEditorViewModel()
    vm.load_blocks_direct([SubtitleBlock.from_seconds(i, i + 0.9, t) for i, t in enumerate(("một", "hai", "ba", "bốn"))], "t")
    vm.blocks[3].locked = True
    from PySide6.QtWidgets import QWidget
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    win = QWidget()
    win.script_editor_panel = SimpleNamespace(vm=vm, commit_pending_edits=lambda: None, apply_block_texts=vm.replace_block_texts)
    monkeypatch.setattr(SystemSettingsManager(), "settings", SystemSettings(translate_language="ja"))
    monkeypatch.setattr(tc.local_llm, "missing_bytes", lambda: 0)
    sent, changed = [], []

    def _run(self, rows, language, _config, builtin, dst, on_result):
        assert (language, builtin, dst) == ("Tiếng Nhật", True, None)  # chạy thẳng theo cài đặt, không hỏi gì
        sent.extend(r[2] for r in rows)
        vm.blocks[2].text = "ba sửa"  # kịch bản đổi trong lúc dịch: câu này không được ghi đè
        on_result(TranslationResult([f"EN {r[2]}" for r in rows]))

    monkeypatch.setattr(tc.TranslateController, "_run", _run)
    ctl = tc.TranslateController(win)
    ctl.script_changed.connect(lambda: changed.append(1))
    before = [(b.start, b.end) for b in vm.blocks]
    ctl.start({1, 2, 3})

    assert sent == ["hai", "ba"]
    assert [b.text for b in vm.blocks] == ["một", "EN hai", "ba sửa", "bốn"]
    assert [(b.start, b.end) for b in vm.blocks] == before and changed == [1]
    vm.undo(0)
    assert vm.blocks[1].text == "hai"
    win.deleteLater()
    app.processEvents()


def test_caption_menu_offers_translate_for_selection():
    from PySide6.QtWidgets import QApplication, QMenu
    from src.ui.components.caption_menu import populate_caption_edit_menu

    app = QApplication.instance() or QApplication([])
    calls = []
    for locked in (False, True):
        menu = QMenu()
        populate_caption_edit_menu(menu, {"all_count": 5, "selected": {1, 2}, "selected_label": "2 câu đang chọn"},
                                   lambda *a: calls.append(a), is_locked=locked, translate_language="vi")
        sub_act = next(a for a in menu.actions() if a.menu() and a.text() == "Dịch phụ đề (2 câu đang chọn)")
        assert sub_act.isEnabled() is not locked
        act = next(a for a in sub_act.menu().actions() if a.text().startswith("Dịch sang Tiếng Việt"))
        if not locked:
            act.trigger()
    assert calls == [("translate", {1, 2}, "2 câu đang chọn")]
    app.processEvents()


def test_translate_settings_live_in_llm_page_and_survive_old_files(tmp_path, monkeypatch):
    """Lựa chọn dịch nằm ở Cài đặt -> LLM: lưu/đọc lại được; tệp cũ thiếu khoá hoặc giá trị lạ vẫn mở bình thường."""
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.processors.subtitle_translator import target_language
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog

    app = QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    path = tmp_path / "config" / "system_settings.json"
    path.parent.mkdir()
    path.write_text('{"translate_engine": 5, "translate_language": "xx"}', encoding="utf-8")
    monkeypatch.setattr(mgr, "config_path", str(path))
    monkeypatch.setattr(mgr, "settings", SystemSettings())
    mgr.load()
    assert (mgr.settings.translate_engine, mgr.settings.translate_output) == ("builtin", "replace")
    assert target_language(mgr.settings.translate_language)[0] == "en"

    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
    combos = (dlg.cmb_tr_language, dlg.cmb_tr_engine, dlg.cmb_tr_output)
    assert [c.currentData() for c in combos] == ["en", "builtin", "replace"]
    for combo, value in zip(combos, ("ko", "provider", "srt")):
        combo.setCurrentIndex(combo.findData(value))
    dlg._action_save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [saved[k] for k in ("translate_language", "translate_engine", "translate_output")] == ["ko", "provider", "srt"]
    dlg.deleteLater()
    app.processEvents()


def test_rechunk_from_menu_runs_directly_and_only_asks_when_media_missing(monkeypatch):
    from types import SimpleNamespace

    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.ui.panels.scripteditor import panel as panel_mod

    cards, runs = [], []

    class _Card:
        def __init__(self, **_kw):
            self.open_settings_requested = SimpleNamespace(connect=lambda _f: None)

    fake = SimpleNamespace(
        vm=SimpleNamespace(blocks=[1, 2, 3], is_rechunking=False), editor_stack=SimpleNamespace(currentIndex=lambda: 1),
        link_sources_interactively=None, rechunk_settings_requested=SimpleNamespace(emit=None),
        inline_card=SimpleNamespace(present=lambda d, on_accept: cards.append(d)),
        _apply_rechunk=lambda cfg, targets, label: runs.append((cfg["mode"], targets, label)))
    monkeypatch.setattr(panel_mod, "RechunkEngineDialog", _Card)
    scope_map = {"selected": ({0, 1}, "2 câu đang chọn"), "all": (None, "Toàn bộ")}

    def _open(audio, ask, **rechunk):
        cards.clear(), runs.clear()
        settings = SystemSettings()
        settings.rechunk_config.update(rechunk)
        monkeypatch.setattr(SystemSettingsManager(), "settings", settings)
        fake._get_active_audio_sources = lambda: audio
        panel_mod.ScriptEditorPanel._open_rechunk_dialog(fake, scope_map, "selected", ask=ask)
        return len(cards), list(runs)

    assert _open(["a.wav"], False) == (0, [("smart", {0, 1}, "2 câu đang chọn")])
    assert _open([], False) == (1, [])  # nhịp thở cần âm thanh: hiện thẻ để liên kết media
    assert _open([], False, mode="text", use_mms_align=False) == (0, [("text", {0, 1}, "2 câu đang chọn")])
    assert _open(["a.wav"], True) == (1, [])  # nút trên thanh công cụ vẫn cho chọn phạm vi


def test_model_download_button_states_and_single_download(monkeypatch):
    """Nút tròn: tải nền có phần trăm, bấm lần nữa để dừng; đang tải thì lượt tải khác và lệnh Dịch bị từ chối."""
    import threading
    import time
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication
    from src.core.event_bus import event_bus
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.services import local_llm
    from src.ui.components import model_download_button as mdb
    from src.ui.components import translate_controller as tc

    app = QApplication.instance() or QApplication([])
    state = {"missing": 3_500_000_000}
    release = threading.Event()

    def _fake(on_progress, cancel_event):
        on_progress(0.42)
        while not release.is_set():
            if cancel_event.is_set():
                raise local_llm.LocalLLMCancelled()
            time.sleep(0.005)
        state["missing"] = 0

    def _wait(cond):
        deadline = time.monotonic() + 10
        while not cond() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        assert cond()

    monkeypatch.setattr(local_llm, "missing_bytes", lambda: state["missing"])
    monkeypatch.setattr(local_llm, "_download_missing", _fake)
    confirms = []
    monkeypatch.setattr(mdb.ThemedConfirmDialog, "ask_confirm", lambda *_a, **_k: confirms.append(1) or True)
    monkeypatch.setattr(SystemSettingsManager(), "settings", SystemSettings())
    notes = []
    event_bus.notify.connect(lambda level, text, _ms: notes.append((level, text)))

    btn = mdb.ModelDownloadButton()
    btn.ensurePolished()
    assert btn.minimumSize() == btn.maximumSize() and btn.minimumWidth() == btn.minimumHeight()  # QSS không được bóp méo nút
    assert btn.isEnabled() and "3.5 GB" in btn.toolTip()
    btn.click()
    _wait(lambda: btn.text() == "42")
    with pytest.raises(RuntimeError):
        local_llm.download()
    vm = SimpleNamespace(blocks=[SubtitleBlock.from_seconds(0, 1, "một")])
    ctl = tc.TranslateController(None)
    ctl._win = SimpleNamespace(script_editor_panel=SimpleNamespace(vm=vm, commit_pending_edits=lambda: None))
    ctl.start()
    assert not ctl.is_busy and any("đang được tải" in text for _level, text in notes) and not confirms

    btn.click()  # bấm lúc đang tải: hỏi rồi dừng
    _wait(lambda: not btn.is_downloading)
    assert confirms == [1] and btn.isEnabled() and btn.text() == "" and not local_llm.is_downloading()

    release.set()
    btn.click()
    _wait(lambda: not btn.is_downloading)
    assert not btn.isEnabled() and "Đã có" in btn.toolTip() and notes[-1][0] == "success"
    btn.deleteLater()
    app.processEvents()


def test_local_llm_server_options(tmp_path, monkeypatch):
    from src.services import local_llm
    from src.services.llm_api_service import BUILTIN_TIMEOUT_SEC

    for physical, logical, expected in ((4, 8, 6), (2, 4, 2), (8, 16, 8), (24, 32, 8), (4, 4, 4)):
        monkeypatch.setattr(local_llm, "physical_cpu_cores", lambda p=physical: p)
        monkeypatch.setattr(local_llm, "logical_cpu_cores", lambda n=logical: n)
        assert local_llm._thread_count() == expected
    # Hẹn giờ tắt tính từ lúc bắt đầu gọi: ngắn hơn giờ chờ thì sẽ cắt ngang câu trả lời
    assert local_llm.IDLE_STOP_SEC > BUILTIN_TIMEOUT_SEC

    seen = []
    monkeypatch.setattr(local_llm, "_log_path", lambda: str(tmp_path / "llm.log"))
    monkeypatch.setattr(local_llm, "_tie_to_app", lambda _p: None)
    monkeypatch.setattr(local_llm.subprocess, "Popen", lambda cmd, **_k: seen.append(cmd))
    local_llm._spawn(False)
    cmd = seen[0]
    assert cmd[cmd.index("--cache-ram") + 1] == "256"    # giới hạn 256 MB giữ KV prefix cache, không phình RAM
    assert cmd[cmd.index("--device") + 1] == "none"
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"


def test_marker_fixer_matches_real_llm_call_signature(monkeypatch):
    """Từng truyền messages=/timeout= mà fetch_ai_sync không nhận: tính năng luôn lỗi khi chạy thật."""
    import inspect

    from src.core.types import SubtitleBlock
    from src.processors.marker_ai_fixer import fix_subtitles_with_marker_comments
    from src.services.llm_api_service import LLMAPIService

    signature = inspect.signature(LLMAPIService.fetch_ai_sync)

    def _fake(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        assert "TARGET_BLOCKS" in bound.arguments["user_prompt"]
        return '[{"id": 0, "text": "học từ sustainable"}]'

    from src.processors import marker_ai_fixer

    monkeypatch.setattr(marker_ai_fixer, "load_llm_api_config", lambda *_a, **_kw: ("http://127.0.0.1:0/v1", "test-model", "local"))
    monkeypatch.setattr(LLMAPIService, "fetch_ai_sync", staticmethod(_fake))
    blocks, stats = fix_subtitles_with_marker_comments(
        [SubtitleBlock.from_seconds(0, 2, "học từ sút tên nơ bồ")],
        [{"start_ms": 0, "end_ms": 2000, "name": "M", "note": "sửa thành sustainable"}])
    assert blocks[0].text == "học từ sustainable" and stats["blocks_modified"] == 1



def test_qwen35_4b_q4_builtin_model_selection_and_restart(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog

    models = {m["id"]: m for m in local_llm.list_builtin_models()}
    assert "gemma-4-e2b" in models
    assert "qwen3.5-4b-q4" in models
    qwen = models["qwen3.5-4b-q4"]
    assert qwen["label"] == "Qwen 3.5 4B Q4"
    assert qwen["filename"] == "Qwen3.5-4B-Q4_K_M.gguf"
    assert qwen["size_bytes"] == 2_740_937_888
    assert len(qwen["sha256"]) == 64

    # Chuyển model trong Cài đặt phải cập nhật nút tải và lưu translate_builtin_model
    app = QApplication.instance() or QApplication([])
    cfg_file = tmp_path / "settings.json"
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(cfg_file)
        mgr.settings = SystemSettings()
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            idx_qwen = dlg.cmb_tr_engine.findData("builtin:qwen3.5-4b-q4")
            assert idx_qwen >= 0
            dlg.cmb_tr_engine.setCurrentIndex(idx_qwen)
            assert "Qwen 3.5 4B Q4" in dlg.btn_tr_download.toolTip()
            dlg._action_save()
            assert mgr.settings.translate_engine == "builtin"
            assert mgr.settings.translate_builtin_model == "qwen3.5-4b-q4"
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings

    # Đổi sang model khác khi server đang chạy model cũ phải tự khởi động lại bằng model mới
    spawned: list[str] = []

    class _FakeProc:
        def __init__(self):
            self.killed = False

        def poll(self):
            return 0 if self.killed else None

        def kill(self):
            self.killed = True

        def wait(self):
            return 0

    def _fake_spawn(_use_gpu, model_id=None):
        spawned.append(local_llm.get_model_spec(model_id)["filename"])
        return _FakeProc(), "http://127.0.0.1:9999", "k"

    monkeypatch.setattr(local_llm, "_proc", None)
    monkeypatch.setattr(local_llm, "_running_model_id", None)
    monkeypatch.setattr(local_llm, "is_available", lambda _mid=None: True)
    monkeypatch.setattr(local_llm, "_has_discrete_gpu", lambda: False)
    monkeypatch.setattr(local_llm, "_spawn", _fake_spawn)
    monkeypatch.setattr(local_llm, "_wait_ready", lambda *_a: True)
    try:
        local_llm.ensure_running("gemma-4-e2b")
        local_llm.ensure_running("qwen3.5-4b-q4")
        assert spawned == ["gemma-4-e2b-it-Q4_K_M.gguf", "Qwen3.5-4B-Q4_K_M.gguf"] or spawned == [
            "gemma-4-E2B-it-Q4_K_M.gguf",
            "Qwen3.5-4B-Q4_K_M.gguf",
        ]
    finally:
        local_llm.stop()



def test_spellcheck_settings_toggle_menu_and_controller(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication, QMenu
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import spellcheck_texts
    from src.ui.components.caption_menu import populate_caption_edit_menu
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.components.translate_controller import TranslateController

    # 1. Processor spellcheck giữ nguyên số dòng, ngắt 2 dòng và chỉ sửa chính tả
    res = spellcheck_texts(
        ["Xin chao\ncac ban", "Hom nay troi dep"],
        lambda _p: "1. Xin chào các bạn\n2. Hôm nay trời đẹp",
    )
    assert res.failed == []
    assert "\n" in res.texts[0] and "Xin chào" in res.texts[0]
    assert res.texts[1] == "Hôm nay trời đẹp"

    # 2. Menu ngữ cảnh hiện Sửa chính tả theo vùng bôi đen hoặc toàn bộ khi bật, và ẩn khi tắt
    _app = QApplication.instance() or QApplication([])
    seen_actions = []
    menu_sel = QMenu()
    populate_caption_edit_menu(
        menu_sel,
        {"selected": {1}, "selected_label": "1 câu", "all_count": 3},
        lambda act, idx, lbl: seen_actions.append((act, idx, lbl)),
        show_spellcheck=True,
    )
    act_sc = next((a for a in menu_sel.actions() if a.text() == "Sửa chính tả (1 câu)"), None)
    assert act_sc is not None
    act_sc.trigger()
    assert seen_actions == [("spellcheck", {1}, "1 câu")]

    menu_all = QMenu()
    populate_caption_edit_menu(menu_all, {"all_count": 3}, lambda *_a: None, show_spellcheck=True)
    assert any(a.text() == "Sửa chính tả (Toàn bộ (3 câu))" for a in menu_all.actions())

    menu_off = QMenu()
    populate_caption_edit_menu(menu_off, {"all_count": 3}, lambda *_a: None, show_spellcheck=False)
    assert not any("Sửa chính tả" in a.text() for a in menu_off.actions())

    # 3. Cài đặt On/Off enable_spellcheck lưu/nạp đúng và Controller tôn trọng cờ này
    cfg_file = tmp_path / "settings.json"
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(cfg_file)
        mgr.settings = SystemSettings()
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.chk_spellcheck.isChecked() is True
            dlg.chk_spellcheck.setChecked(False)
            dlg._action_save()
            assert mgr.settings.enable_spellcheck is False
        finally:
            dlg.close()
            dlg.deleteLater()

        # Khi tắt -> start(mode="spellcheck") không chạy _run
        applied = []
        blocks = [SubtitleBlock.from_seconds(0, 2, "Xin chao")]
        panel = SimpleNamespace(
            vm=SimpleNamespace(blocks=blocks, current_file_path=""),
            commit_pending_edits=lambda: None,
            apply_block_texts=lambda ch: applied.append(ch) or True,
        )
        fake_win = QObject()
        fake_win.script_editor_panel = panel
        ctrl = TranslateController(fake_win)
        ran = []
        monkeypatch.setattr(ctrl, "_run", lambda *a, **kw: ran.append((a, kw)))
        ctrl.start(None, mode="spellcheck")
        assert ran == []

        # Khi bật -> start(None, mode="spellcheck") gọi _run với mode="spellcheck"
        mgr.settings.enable_spellcheck = True
        monkeypatch.setattr(ctrl, "_confirm_download", lambda *_a, **_kw: True)
        ctrl.start({0}, mode="spellcheck")
        assert len(ran) == 1 and ran[0][1].get("mode") == "spellcheck"
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_local_llm_runtime_tuning_and_settings_ui(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog

    # 1. Mặc định tối ưu: KV cache q8_0, Flash Attention on, threads & threads_batch hợp lệ
    opts = local_llm.get_runtime_options()
    assert opts["cache_type_k"] == "q8_0"
    assert opts["cache_type_v"] == "q8_0"
    assert opts["flash_attn"] == "on"
    assert opts["context_tokens"] == 8192
    assert opts["threads"] >= 1
    assert opts["threads_batch"] >= opts["threads"]

    cmd = local_llm.build_server_command(9000, "abc", use_gpu=False, model_id="qwen3.5-4b-q4", runtime_opts=opts)
    for flag in ("-ctk", "q8_0", "-ctv", "q8_0", "-fa", "on", "-tb", "-b", "-ub", "-c", "8192", "-n", "2048"):
        assert flag in cmd

    # An toàn: tắt Flash Attention thì V-cache lượng tử hoá tự lùi về f16 để llama-server không lỗi
    safe_opts = local_llm.get_runtime_options({"flash_attn": "off", "cache_type_v": "q4_0"})
    assert safe_opts["cache_type_v"] == "f16"

    # 2. Giao diện Cài đặt hiển thị, nạp và lưu cấu hình runtime LLM cục bộ
    QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path = mgr.config_path
    orig_settings = mgr.settings
    try:
        mgr.config_path = str(tmp_path / "system_settings.json")
        mgr.settings = SystemSettings()
        stopped = []
        monkeypatch.setattr(local_llm, "stop", lambda: stopped.append(True))

        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.cmb_llm_ctk.currentData() == "q8_0"
            assert dlg.cmb_llm_ctv.currentData() == "q8_0"
            assert dlg.cmb_llm_fa.currentData() == "on"
            assert dlg.cmb_llm_ctx.currentData() == 8192

            dlg.cmb_llm_gpu_mode.setCurrentIndex(dlg.cmb_llm_gpu_mode.findData("cpu"))
            dlg.cmb_llm_ctx.setCurrentIndex(dlg.cmb_llm_ctx.findData(16384))
            dlg.cmb_llm_ctk.setCurrentIndex(dlg.cmb_llm_ctk.findData("q4_0"))
            dlg.cmb_llm_ctv.setCurrentIndex(dlg.cmb_llm_ctv.findData("q4_0"))
            dlg.spin_llm_threads.setValue(6)
            dlg.spin_llm_threads_batch.setValue(10)
            dlg._action_save()

            saved = mgr.settings.local_llm_config
            assert saved["gpu_mode"] == "cpu"
            assert saved["context_tokens"] == 16384
            assert saved["cache_type_k"] == "q4_0"
            assert saved["cache_type_v"] == "q4_0"
            assert saved["threads"] == 6
            assert saved["threads_batch"] == 10
            assert stopped, "Đổi cấu hình runtime phải dừng server cũ để lần sau nạp tham số mới"
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_timeline_caption_action_dispatches_spellcheck():
    from types import SimpleNamespace
    from src.ui.main_window import AppWindow

    called = []
    fake_win = SimpleNamespace(
        _is_ai_busy=lambda: False,
        script_editor_panel=SimpleNamespace(_clean_to_full_block_index=lambda i: i + 1),
        spellcheck_subtitles=lambda idxs: called.append(idxs),
    )
    AppWindow._on_timeline_caption_action(fake_win, "spellcheck", {0, 2}, "selected")
    AppWindow._on_timeline_caption_action(fake_win, "spellcheck", None, "all")
    assert called == [{1, 3}, None]


def test_translation_styles_custom_and_new_track_output(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    from src.core.sequence import Sequence
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import (
        BUILTIN_TRANSLATION_STYLES,
        TranslationResult,
        resolve_translation_style,
        translate_texts,
    )
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.components.translate_controller import TranslateController

    # 1. Preset & custom style được đưa vào prompt dịch
    assert len(BUILTIN_TRANSLATION_STYLES) >= 4
    custom = [{"id": "custom_tech", "name": "Tech", "instruction": "Giữ nguyên thuật ngữ AI."}]
    sid, name, instr = resolve_translation_style("custom_tech", custom)
    assert (sid, name, instr) == ("custom_tech", "Tech", "Giữ nguyên thuật ngữ AI.")

    seen_prompts = []
    res = translate_texts(
        ["Hello world"], "Tiếng Việt",
        lambda p: (seen_prompts.append(p) or "1. Xin chào thế giới"),
        style_instruction=instr,
    )
    assert res.texts == ["Xin chào thế giới"]
    assert "Giữ nguyên thuật ngữ AI." in seen_prompts[0]

    # 2. Cài đặt hiển thị phong cách dịch, cho phép lưu custom style và chọn new_track ở combobox Kết quả
    QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "settings.json")
        mgr.settings = SystemSettings()
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.cmb_tr_output.findData("new_track") >= 0
            dlg._custom_translation_styles.append(custom[0])
            dlg._reload_tr_styles("custom_tech")
            dlg.cmb_tr_output.setCurrentIndex(dlg.cmb_tr_output.findData("new_track"))
            dlg._action_save()
            assert mgr.settings.translate_style == "custom_tech"
            assert mgr.settings.custom_translation_styles == custom
            assert mgr.settings.translate_output == "new_track"
        finally:
            dlg.close()
            dlg.deleteLater()

        # 3. TranslateController tạo track phụ đề mới khi translate_output == 'new_track'
        seq = Sequence("T")
        c1 = seq.active_caption_track
        src_blocks = [SubtitleBlock.from_seconds(0, 2, "Hello world")]
        c1.subtitle_blocks = list(src_blocks)
        focused = []
        refreshed = []

        class _FakeSig:
            def emit(self):
                refreshed.append("sig")

        fake_canvas = SimpleNamespace(
            sequence=seq,
            add_track=lambda k: seq.add_track(k),
            refresh_layout=lambda: refreshed.append("layout"),
            track_state_changed=_FakeSig(),
            update=lambda: refreshed.append("update"),
        )
        fake_win = QObject()
        fake_win.script_editor_panel = SimpleNamespace(
            vm=SimpleNamespace(blocks=src_blocks, current_file_path=""),
            commit_pending_edits=lambda: None,
        )
        fake_win.media_studio = SimpleNamespace(audio_station=SimpleNamespace(timeline_canvas=fake_canvas))
        fake_win._on_caption_track_focused = lambda tr: focused.append(tr.name)

        ctrl = TranslateController(fake_win)
        ctrl._create_new_caption_track([0], [("00:00:00,000", "00:00:02,000", "Hello world")],
                                       TranslationResult(["Xin chào thế giới"]), "vi", "Tiếng Việt")
        assert len([t for t in seq.tracks if t.kind == "caption"]) == 2
        assert focused == ["C2"]
        assert seq.active_caption_track.subtitle_blocks[0].text == "Xin chào thế giới"
        assert c1.subtitle_blocks[0].text == "Hello world"
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_spellcheck_strips_echoed_line_numbers_from_llm():
    from src.processors.subtitle_translator import spellcheck_texts

    # Model nhỏ lặp lại số thứ tự ("1. 1. 我每天...") khi gốc không có số
    res = spellcheck_texts(
        ["我每天早上七点起床,", "1. Bước một giữ nguyên"],
        lambda _p: "1. 1. 我每天早上七点起床,\n2. 1. Bước một giữ nguyên",
    )
    assert res.texts == ["我每天早上七点起床，", "1. Bước một giữ nguyên"]


def test_context_menu_language_submenu_and_track_stack_edge_cases():
    from types import SimpleNamespace
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication, QMenu
    from src.core.sequence import Sequence
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import TranslationResult
    from src.services.project_service import sequence_from_dict, sequence_to_dict
    from src.ui.components.caption_menu import populate_caption_edit_menu
    from src.ui.components.translate_controller import TranslateController

    # 1. Menu chuột phải có menu con chọn ngôn ngữ dịch và phát đúng mã ngôn ngữ
    QApplication.instance() or QApplication([])
    seen = []
    menu = QMenu()
    populate_caption_edit_menu(
        menu,
        {"all_count": 4, "selected": {0}, "selected_label": "1 câu"},
        lambda *a: seen.append(a),
        translate_language="en",
    )
    sub_act = next(a for a in menu.actions() if a.menu() and a.text() == "Dịch phụ đề (1 câu)")
    ja_act = next(a for a in sub_act.menu().actions() if a.text() == "Tiếng Nhật")
    ja_act.trigger()
    assert seen == [("translate:ja", {0}, "1 câu")]

    # 2. Stack theo ngôn ngữ + các trường hợp biên/góc
    seq = Sequence("S")
    c1 = seq.caption_main
    b0 = SubtitleBlock.from_seconds(0, 2, "Xin chào")
    b1 = SubtitleBlock.from_seconds(2, 4, "Hẹn gặp lại")
    c1.subtitle_blocks = [b0, b1]

    # 2a. Dịch đoạn [0..2s] sang EN -> tạo C2 (caption_language='en')
    t1, created1 = seq.resolve_translation_track(c1, "en", [(0, 2000)])
    assert created1 is True and t1.name == "C2" and t1.caption_language == "en"
    t1.subtitle_blocks = [SubtitleBlock.from_seconds(0, 2, "Hello", source="translate:en")]

    # 2b. Dịch thêm đoạn [2..4s] sang EN (không chồng lấn) -> ghi thẳng vào C2, KHÔNG tạo C3
    t2, created2 = seq.resolve_translation_track(c1, "en", [(2000, 4000)])
    assert created2 is False and t2 is t1
    t2.subtitle_blocks.append(SubtitleBlock.from_seconds(2, 4, "See you", source="translate:en"))

    # 2c. Dịch lại đoạn [0..2s] sang EN khi C2 đã có bản dịch -> tạo C3 bên trên C2
    t3, created3 = seq.resolve_translation_track(c1, "en", [(0, 2000)])
    assert created3 is True and t3.name == "C3" and t3.caption_language == "en"
    assert seq.caption_tracks()[0] is t3
    t3.subtitle_blocks = [SubtitleBlock.from_seconds(0, 2, "Hi there", source="translate:en")]

    # 2d. C3 bị khoá -> vẫn còn đoạn [2..4s] trống nhưng bị khoá nên tạo C4 bên trên
    t3.locked = True
    t4, created4 = seq.resolve_translation_track(c1, "en", [(2000, 4000)])
    assert created4 is True and t4.name == "C4"

    # 2e. User trộn ngôn ngữ (đưa khối translate:ja vào C4 vốn là 'en') -> nhận diện __mixed__, không ghi đè bừa
    t4.subtitle_blocks = [
        SubtitleBlock.from_seconds(0, 2, "Hi", source="translate:en"),
        SubtitleBlock.from_seconds(2, 4, "またね", source="translate:ja"),
    ]
    assert seq.effective_caption_language(t4) == "__mixed__"
    seq.refresh_caption_track_language(t4)
    assert t4.caption_language == ""

    # 2f. Track trống hoàn toàn (VD user thêm sẵn C5 hoặc xoá hết khối) -> tái sử dụng luôn
    c5 = seq.add_track("caption")
    t5, created5 = seq.resolve_translation_track(c1, "ko", [(0, 2000)])
    assert created5 is False and t5 is c5 and t5.caption_language == "ko"

    # 2g. Lưu/mở lại Sequence giữ nguyên caption_language
    restored = sequence_from_dict(sequence_to_dict(seq))
    assert any(tr.name == "C5" and tr.caption_language == "ko" for tr in restored.caption_tracks())

    # 2h. User đổi active track trong lúc LLM đang chạy nền: snapshot bảo toàn dữ liệu, không làm hỏng track đang xem
    seq2 = Sequence("Live")
    src = seq2.caption_main
    src.subtitle_blocks = [b0, b1]
    other = seq2.add_track("caption")
    other.caption_language = "fr"
    other.subtitle_blocks = [SubtitleBlock.from_seconds(0, 2, "Bonjour", source="translate:fr")]
    seq2.set_active_caption_track(other)  # giả lập user chuyển sang track Pháp trong khi dịch C1 -> vi

    focused = []
    class _Sig:
        def emit(self): pass
    fake_canvas = SimpleNamespace(
        sequence=seq2, duration_ms=60000, _other_cap_cache={},
        add_track=lambda k: seq2.add_track(k),
        refresh_layout=lambda: None, track_state_changed=_Sig(), update=lambda: None,
    )
    fake_win = QObject()
    fake_win.script_editor_panel = SimpleNamespace(vm=SimpleNamespace(blocks=list(other.subtitle_blocks), current_file_path=""))
    fake_win.media_studio = SimpleNamespace(audio_station=SimpleNamespace(timeline_canvas=fake_canvas))
    fake_win._on_caption_track_focused = lambda tr: focused.append(tr.name)

    ctrl = TranslateController(fake_win)
    snap = [(0, b0.start, b0.end, b0.start_ms, b0.end_ms, None, "")]
    ctrl._create_new_caption_track(
        [0], [(b0.start, b0.end, b0.text)], TranslationResult(["Hello"]),
        "en", "Tiếng Anh", src_track=src, snapshot=snap,
    )
    assert other.subtitle_blocks[0].text == "Bonjour"
    assert seq2.active_caption_track.caption_language == "en"
    assert seq2.active_caption_track.subtitle_blocks[0].text == "Hello"
    assert focused == [seq2.active_caption_track.name]


def test_qwen35_2b_q4_and_translation_pipeline_optimizations(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.processors.subtitle_translator import (
        BATCH_SIZE,
        build_spellcheck_system_prompt,
        build_translation_system_prompt,
        translate_texts,
    )
    from src.services import local_llm
    from src.services.llm_api_service import BUILTIN_BASE_URL, LLMAPIService
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog

    # 1. Model Qwen 3.5 2B Q4 có trong danh sách builtin và xuất hiện trên UI Cài đặt
    spec = local_llm.get_model_spec("qwen3.5-2b-q4")
    assert spec["filename"] == "Qwen3.5-2B-Q4_K_M.gguf" and spec["size_bytes"] == 1_280_835_840
    QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "settings.json")
        mgr.settings = SystemSettings()
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.cmb_tr_engine.findData("builtin:qwen3.5-2b-q4") >= 0
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings

    # 2. Tối ưu prompt: BATCH_SIZE >= 20, rule/style tách sang system_prompt, user_prompt gọn để ăn KV cache
    assert BATCH_SIZE >= 20
    sys_tr = build_translation_system_prompt("Tiếng Việt", "Ngắn gọn, súc tích.")
    assert "Ngắn gọn, súc tích." in sys_tr and "Tiếng Việt" in sys_tr
    assert "trả về đúng số dòng" in build_spellcheck_system_prompt().lower()

    calls = []
    def _batch_retry_ask(prompt: str) -> str:
        calls.append(prompt)
        assert "Phong cách dịch:" not in prompt  # rule đã nằm ở system_prompt
        if len(calls) == 1:
            return "1. Một"  # thiếu dòng 2 và 3
        return "1. Hai\n2. Ba"  # gom 2 câu thiếu hỏi chung trong 1 lượt retry

    res = translate_texts(["One", "Two", "Three"], "Tiếng Việt", _batch_retry_ask, include_rules=False)
    assert res.texts == ["Một", "Hai", "Ba"] and res.failed == []
    assert len(calls) == 2

    # 3. cache_prompt=True chỉ gửi tới llama-server nội bộ
    seen_payloads = []
    class _FakeResp:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "ok"}}]}
    class _FakeClient:
        is_closed = False
        def post(self, _ep, headers=None, json=None, timeout=None):
            seen_payloads.append(json)
            return _FakeResp()

    monkeypatch.setattr(local_llm, "ensure_running", lambda: ("http://127.0.0.1:9999/v1", "k"))
    monkeypatch.setattr(LLMAPIService, "_sync_client", _FakeClient(), raising=False)
    LLMAPIService.fetch_ai_sync(BUILTIN_BASE_URL, "", "local", "sys", "usr")
    LLMAPIService.fetch_ai_sync("https://api.example.com/v1", "sk-1", "gpt", "sys", "usr")
    assert seen_payloads[0].get("cache_prompt") is True
    assert "cache_prompt" not in seen_payloads[1]


def test_delete_builtin_model_and_timeline_caption_drag_create_and_snap(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    # 1. Nút xoá model trong Cài đặt: bật khi có tệp, xoá xong thì tắt và dọn file
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(local_llm, "llm_dir", lambda: str(tmp_path))
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "settings.json")
        mgr.settings = SystemSettings(translate_builtin_model="qwen3.5-2b-q4")
        gguf = tmp_path / local_llm.get_model_spec("qwen3.5-2b-q4")["filename"]
        gguf.write_bytes(b"fake-gguf")
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.btn_tr_delete.isEnabled() is True
            img = dlg.btn_tr_delete.icon().pixmap(14, 14).toImage()
            assert any(
                img.pixelColor(x, y).alpha() > 0
                for x in range(img.width()) for y in range(img.height())
            ), "Icon nút xoá model bị rỗng/trong suốt"
            monkeypatch.setattr(ThemedConfirmDialog, "ask_confirm", lambda *_a, **_kw: True)
            dlg._on_delete_tr_model()
            assert not gguf.exists()
            assert dlg.btn_tr_delete.isEnabled() is False
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings

    # 2. Timeline: kéo lên trên track phụ đề cao nhất nhận lệnh tạo track mới & snap giữa các caption track
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(1000, 360)
        c1 = canvas.sequence.caption_main
        c2 = canvas.sequence.add_track("caption")
        c2.subtitle_blocks = [SubtitleBlock.from_seconds(3.5, 5.2, "Track C2")]
        canvas._relayout()

        top_y, _ = canvas._row(c2)
        assert canvas._should_create_caption_track_at(top_y - 2.0) is True
        assert canvas._should_create_caption_track_at(top_y + 5.0) is False

        targets = canvas._collect_snap_targets()
        assert 3500 in targets and 5200 in targets

        c2.hidden = True
        hidden_targets = canvas._collect_snap_targets()
        assert 3500 not in hidden_targets and 5200 not in hidden_targets
    finally:
        canvas.close()
        canvas.deleteLater()


def test_sentence_aware_translation_splits_target_rhythm_and_distributes_time(tmp_path):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    from src.core.sequence import Sequence
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import (
        SentenceTranslateResult,
        split_translated_sentence,
        translate_sentence_blocks,
    )
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.components.translate_controller import TranslateController

    # 1. Mảnh vụn tiếng Việt không dấu chấm, gap=0ms -> gom câu & chia lại nhịp tiếng Nhật tự nhiên
    cues = [
        (0, 1203, "Thiết bị được sử dụng"),
        (1203, 2665, "Sớm nhất để tính toán"),
        (2665, 4489, "Đó là bàn tính abacus"),
        (4489, 5411, "Được phát minh ra"),
        (5411, 6874, "Ở mesopotamia"),
        (6874, 8458, "Vào khoảng 2.500 năm"),
        (8458, 9740, "Trước công nguyên"),
        (9740, 10702, "Nó là một máy tính"),
        (10702, 11944, "Hoạt động bằng tay"),
        (11944, 13888, "Giúp cộng và trừ nhiều số"),
    ]

    def _mock_ask(prompt: str) -> str:
        # Bước 1 (gom câu): chỉ trả khoảng số '1-7, 8-10'
        if "1..10" in prompt:
            return "1-7, 8-10"
        # Bước 2 (dịch câu đã ghép): giả lập model nhỏ nhại lại tiếng Việt ở đầu rồi mới viết tiếng Nhật bên dưới
        return (
            "1. Thiết bị được sử dụng sớm nhất để tính toán đó là bàn tính abacus\n"
            "2. Nó là một máy tính hoạt động bằng tay\n"
            "1. 最も初期の計算器具は、紀元前2500年頃にメソポタミアで発明されたそろばんです。\n"
            "2. 手動で動作し、多くの数の加減算を行う計算機です。"
        )

    res = translate_sentence_blocks(cues, "Tiếng Nhật", "ja", _mock_ask, include_rules=False)
    assert res.failed_spans == []
    assert len(res.cues) >= 3
    # Khóa biên câu 1-7 [0..9740ms] và 8-10 [9740..13888ms] chính xác không trôi sync
    assert res.cues[0]["start_ms"] == 0
    assert res.cues[-1]["end_ms"] == 13888
    assert any(c["end_ms"] == 9740 for c in res.cues)
    # Bảo toàn nguyên con số 2500 (không bị cắt đôi '25 / 00') và không lọt tiếng Việt nhại lại
    joined = "".join(c["text"].replace("\n", "") for c in res.cues)
    assert "2500" in joined and "そろばん" in joined and "Thiết bị" not in joined
    for idx in range(len(res.cues) - 1):
        assert res.cues[idx]["end_ms"] <= res.cues[idx + 1]["start_ms"]
        assert res.cues[idx]["start_ms"] < res.cues[idx]["end_ms"]

    # Từ chối khi model trả hoàn toàn ngôn ngữ gốc thay vì ngôn ngữ đích
    from src.processors.subtitle_translator import translate_texts
    try:
        translate_texts(
            ["Thiết bị được sử dụng để tính toán"],
            "Tiếng Anh",
            lambda _p: "1. Thiết bị được sử dụng để tính toán",
            lang_code="en",
            include_rules=False,
        )
        assert False, "Phải từ chối kết quả nhại nguyên tiếng gốc"
    except RuntimeError:
        pass

    # Tiếng Anh câu dài tự ngắt ở biên từ hợp lý
    en_pieces = split_translated_sentence(
        "The earliest device used for calculating was the abacus, which was invented in Mesopotamia around 2,500 BC.",
        "en", 9740,
    )
    assert len(en_pieces) >= 2 and all(len(line) <= 45 for p in en_pieces for line in p.splitlines())

    # 2. Cài đặt hiển thị và lưu translate_mode
    QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "settings.json")
        mgr.settings = SystemSettings()
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.cmb_tr_mode.currentData() == "smart_balanced"
            assert dlg.cmb_tr_mode.findData("smart_sentence") >= 0
            assert dlg.cmb_tr_mode.findData("line_by_line") >= 0
            dlg.cmb_tr_mode.setCurrentIndex(dlg.cmb_tr_mode.findData("line_by_line"))
            dlg._action_save()
            assert mgr.settings.translate_mode == "line_by_line"
        finally:
            dlg.close()
            dlg.deleteLater()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings

    # 3. TranslateController._create_new_caption_track nhận SentenceTranslateResult (khác số lượng khối gốc)
    seq = Sequence("T")
    c1 = seq.caption_main
    c1.subtitle_blocks = [SubtitleBlock.from_seconds(s / 1000.0, e / 1000.0, t) for s, e, t in cues]
    class _Sig:
        def emit(self): pass
    order = []
    fake_canvas = SimpleNamespace(
        sequence=seq, duration_ms=60000, _other_cap_cache={},
        add_track=lambda k: seq.add_track(k),
        refresh_layout=lambda: order.append("refresh"), track_state_changed=_Sig(), update=lambda: None,
    )
    fake_win = QObject()
    fake_win.script_editor_panel = SimpleNamespace(vm=SimpleNamespace(blocks=list(c1.subtitle_blocks), current_file_path=""))
    fake_win.media_studio = SimpleNamespace(audio_station=SimpleNamespace(timeline_canvas=fake_canvas))
    fake_win._on_caption_track_focused = lambda _tr: order.append("focus")

    ctrl = TranslateController(fake_win)
    ctrl._create_new_caption_track(list(range(len(cues))), [], res, "ja", "Tiếng Nhật", src_track=c1)
    c2 = seq.active_caption_track
    assert c2 is not c1 and c2.caption_language == "ja"
    assert len(c2.subtitle_blocks) == len(res.cues) and len(c1.subtitle_blocks) == len(cues)
    assert order == ["refresh", "focus"]


def test_timeline_canvas_row_survives_unrelayout_active_caption_and_cut_preview():
    from PySide6.QtWidgets import QApplication
    from src.core.types import SubtitleBlock
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    QApplication.instance() or QApplication([])
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(800, canvas.height())
        canvas.set_duration(60000)
        c2 = canvas.sequence.add_track("caption")
        c2.subtitle_blocks = [SubtitleBlock.from_seconds(0.0, 2.0, "Hello world")]
        canvas.sequence.set_active_caption_track(c2)
        canvas.sub_blocks = [(0, 2000)]
        canvas.sub_texts = ["Hello world"]
        canvas.sub_locked = [False]
        canvas.sub_disabled = [False]
        # Trước khi refresh_layout() được gọi, cả set_cut_preview lẫn paintEvent không được StopIteration
        canvas.set_cut_preview(("Hello", "world", 1000))
        pix = canvas.grab()
        assert not pix.isNull()
        top, bot = canvas._row(c2)
        assert bot > top
        # Track không còn trong sequence vẫn fallback an toàn
        orphan = type(c2)("caption", "Ghost")
        otop, obot = canvas._row(orphan)
        assert obot > otop
    finally:
        canvas.close()
        canvas.deleteLater()


def test_sweet_spot_mode_uses_source_rechunk_config_and_wires_semantic_llm(tmp_path, monkeypatch):
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.processors import semantic_rechunker
    from src.processors.subtitle_translator import (
        distribute_span_timings,
        split_translated_sentence,
        translate_sentence_blocks,
    )
    from src.services import local_llm
    from src.services.llm_api_service import BUILTIN_BASE_URL, BUILTIN_PROVIDER_ID, LLMAPIService

    # 1. semantic_rechunker nối đúng với local_llm khi chọn model tích hợp sẵn
    mgr = SystemSettingsManager()
    orig_settings = mgr.settings
    try:
        mgr.settings = SystemSettings(translate_engine="builtin", translate_builtin_model="qwen3.5-2b-q4")
        LLMAPIService.save_llm_config(
            base_dir=str(tmp_path),
            provider_id=BUILTIN_PROVIDER_ID,
            base_url=BUILTIN_BASE_URL,
            model_name="qwen3.5-2b-q4",
            api_key="",
        )
        ensured = []
        monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 0)
        monkeypatch.setattr(local_llm, "ensure_running", lambda mid=None: (ensured.append(mid), ("http://127.0.0.1:9911/v1", "k-local"))[1])
        called = []
        monkeypatch.setattr(
            LLMAPIService,
            "fetch_ai_sync",
            staticmethod(lambda **kw: (called.append((kw["base_url"], kw["api_key"], kw["model_name"])), "[0, 3]")[1]),
        )
        url, mname, key = semantic_rechunker.load_llm_api_config(str(tmp_path))
        assert url == "http://127.0.0.1:9911/v1" and key == "k-local" and ensured == ["qwen3.5-2b-q4"]
        # Ngay cả khi ai_chat_api.json còn trỏ LM Studio cũ nhưng settings đang chọn 'builtin' và model sẵn trên đĩa -> vẫn chạy local_llm
        LLMAPIService.save_llm_config(
            base_dir=str(tmp_path), provider_id="lm_studio",
            base_url="http://localhost:1234/v1", model_name="local-model", api_key="lm-studio",
        )
        url2, _, _ = semantic_rechunker.load_llm_api_config(str(tmp_path))
        assert url2 == "http://127.0.0.1:9911/v1"
        out_blocks = semantic_rechunker.rechunk_by_llm(
            [SubtitleBlock.from_seconds(0.0, 4.0, "Tôi hôm nay đi học rất sớm")],
            max_words=4,
            max_chars_per_line=24,
            max_lines=1,
            base_dir=str(tmp_path),
        )
        assert called and called[0][0] == "http://127.0.0.1:9911/v1" and len(out_blocks) >= 2
    finally:
        mgr.settings = orig_settings

    # 2. Điểm ngọt SVO (tiếng Anh): giữ tách các vế vốn đã đủ ý/nhịp từ bản gốc mà không gọi gộp quá tay
    svo_cues = [
        (0, 2200, "Hôm nay chúng ta học về máy tính,"),
        (2250, 4600, "vì vậy hãy mở sách bài tập ra nhé"),
    ]
    svo_prompts = []

    def _ask_svo(prompt: str) -> str:
        svo_prompts.append(prompt)
        return (
            "1. Today we are learning about computers,\n"
            "2. so please open your workbooks."
        )

    src_cfg = {"max_chars_per_line": 24, "max_lines": 1, "max_duration_sec": 4.0, "hard_gap_ms": 350, "max_words": 10}
    svo_res = translate_sentence_blocks(
        svo_cues, "Tiếng Anh", "en", _ask_svo,
        include_rules=False, balance_mode="smart_balanced", source_rechunk_config=src_cfg,
    )
    # Khối vốn có nhịp vế rõ ràng -> không cần gọi LLM gom, giữ tách đúng biên 2200/2250ms
    assert len(svo_prompts) == 1 and "Cần dịch:" in svo_prompts[0]
    assert len(svo_res.cues) >= 2 and any(c["end_ms"] == 2200 for c in svo_res.cues)

    # 3. Kế thừa cấu hình chia gốc (24 CPL, 1 dòng) sang split_translated_sentence cho cả Latin & CJK
    short_en = split_translated_sentence(
        "Today we learn about computers and how they work.", "en", 3800, source_rechunk_config=src_cfg
    )
    assert len(short_en) >= 2 and all("\n" not in p and len(p) <= 26 for p in short_en)
    short_ja = split_translated_sentence(
        "今日はコンピューターの基本的な仕組みについて学びます。", "ja", 4200, source_rechunk_config=src_cfg
    )
    assert len(short_ja) >= 2 and all("\n" not in p for p in short_ja)

    # 4. Trần mềm ở Điểm ngọt chặn LLM gộp cả 14 mảnh dài và tách tại khe nghỉ, đồng thời distribute_span_timings neo đúng khe nghỉ
    long_cues = [
        (i * 1000, i * 1000 + (700 if i == 6 else 950), f"mảnh nội dung số {i}" + ("," if i == 6 else ""))
        for i in range(14)
    ]
    long_res = translate_sentence_blocks(
        long_cues, "Tiếng Nhật", "ja",
        lambda p: "1-14" if "1..14" in p else "\n".join(f"{k}. これはテストの字幕メッセージです。" for k in range(1, 5)),
        include_rules=False, balance_mode="smart_balanced",
        source_rechunk_config={"max_chars_per_line": 42, "max_lines": 2, "max_duration_sec": 5.0, "hard_gap_ms": 350},
    )
    assert len(long_res.cues) >= 2 and any(c["end_ms"] == 6700 for c in long_res.cues)

    gap_timed = distribute_span_timings(
        ["Hello everyone,", "welcome back today."],
        0, 3000,
        span_cues=[(0, 1300, "Xin chào mọi người"), (1600, 3000, "chào mừng quay lại")],
    )
    assert gap_timed[0]["end_ms"] == 1300 and gap_timed[1]["start_ms"] == 1600


def test_universal_split_dedupe_auto_spellcheck_and_prewarm(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QWidget
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.processors.subtitle_translator import split_translated_sentence, translate_texts
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.components.translate_controller import TranslateController

    # 1. Tổng quát: không cắt đôi số '2.500' / '2. 500', không tạo cue siêu ngắn, ưu tiên giữ cụm từ dính nghĩa
    de_pieces = split_translated_sentence(
        "Es wurde in Mesopotamien vor etwa 2. 500 Jahren erfunden.",
        "de", 4000,
        source_rechunk_config={"max_chars_per_line": 28, "max_lines": 1, "max_duration_sec": 4.0},
    )
    assert any("2.500" in p for p in de_pieces)
    assert all(not p.rstrip().endswith("2.") and not p.startswith("500") for p in de_pieces)

    ko_pieces = split_translated_sentence(
        "예를 들어 한 마을에 수천 명의 사람들이 살고 있어요.",
        "ko", 4200,
        source_rechunk_config={"max_chars_per_line": 30, "max_lines": 1, "max_duration_sec": 4.0},
    )
    assert not any(p.rstrip().endswith("한") for p in ko_pieces)

    # 2. Chống lặp nguyên câu trong bản dịch (mọi ngôn ngữ)
    dedup = translate_texts(
        ["Quy mô của xã hội đã dần trở nên lớn hơn"],
        "Tiếng Đức",
        lambda _p: "1. Die Größe der Gesellschaft hat sich allmählich verändert. Die Größe der Gesellschaft hat sich allmählich verändert.",
        lang_code="de",
        include_rules=False,
    )
    assert dedup.texts[0] == "Die Größe der Gesellschaft hat sich allmählich verändert."

    # 3. Cài đặt auto_spellcheck_after_generate & keep_local_llm_warm + silent_unready không hiện modal khi thiếu model
    QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "settings.json")
        mgr.settings = SystemSettings()
        kept, prewarmed = [], []
        monkeypatch.setattr(local_llm, "set_idle_keep_alive", lambda flag: kept.append(flag))
        monkeypatch.setattr(local_llm, "prewarm_async", lambda mid=None: (prewarmed.append(mid), True)[1])

        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert not dlg.chk_auto_spellcheck.isChecked()
            assert dlg.chk_llm_prewarm.isChecked()
            dlg.chk_auto_spellcheck.setChecked(True)
            dlg.chk_llm_prewarm.setChecked(True)
            dlg._action_save()
            assert mgr.settings.auto_spellcheck_after_generate is True
            assert mgr.settings.keep_local_llm_warm is True
            assert kept[-1] is True and prewarmed
        finally:
            dlg.close()
            dlg.deleteLater()

        # silent_unready=True bỏ qua nhẹ nhàng khi model chưa tải (không bật hộp thoại xác nhận tải)
        win = QWidget()
        win.script_editor_panel = SimpleNamespace(
            vm=SimpleNamespace(blocks=[SubtitleBlock("00:00:00,000", "00:00:02,000", "xin chao")]),
            commit_pending_edits=lambda: None,
        )
        ctrl = TranslateController(win)
        monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 123456)
        monkeypatch.setattr(ctrl, "_confirm_download", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Không được hỏi tải khi chạy tự động")))
        ctrl.start(mode="spellcheck", silent_unready=True)
        assert not ctrl.is_busy

        # 4. Dịch toàn bộ kịch bản với Kết quả='replace' + Nhịp='smart_balanced' vẫn chạy translate_sentence_blocks và hỗ trợ 1 bước Undo
        from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

        vm2 = ScriptEditorViewModel()
        vm2.load_blocks_direct([
            SubtitleBlock("00:00:00,000", "00:00:01,500", "The city feels"),
            SubtitleBlock("00:00:01,500", "00:00:03,500", "noticeably cooler"),
            SubtitleBlock("00:00:03,500", "00:00:05,500", "after the rain."),
        ], "s")
        win2 = QWidget()
        win2.script_editor_panel = SimpleNamespace(vm=vm2, commit_pending_edits=lambda: None, apply_block_texts=vm2.replace_block_texts)
        mgr.settings = SystemSettings(translate_language="vi", translate_mode="smart_balanced", translate_output="replace")
        monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 0)
        monkeypatch.setattr(local_llm, "ensure_running", lambda *_a, **_k: ("http://127.0.0.1:5/v1", "k"))
        monkeypatch.setattr(
            LLMAPIService,
            "fetch_ai_sync",
            staticmethod(lambda _b, _k, _m, _s, prompt, **_kw: "1. Thành phố trở nên mát mẻ hơn rõ rệt sau cơn mưa." if "Cần dịch:" in prompt else "1-3"),
        )
        ctrl2 = TranslateController(win2)
        from PySide6.QtCore import QEventLoop, QTimer
        ctrl2.start(target_indices=None)
        lp = QEventLoop()
        pt = QTimer()
        pt.timeout.connect(lambda: None if ctrl2.is_busy else lp.quit())
        pt.start(20)
        QTimer.singleShot(5000, lp.quit)
        lp.exec()
        pt.stop()
        assert not ctrl2.is_busy
        assert "mát mẻ" in " ".join(b.text for b in vm2.blocks)
        assert vm2.blocks[-1].end_ms == 5500
        vm2.undo(0)
        assert [b.text for b in vm2.blocks] == ["The city feels", "noticeably cooler", "after the rain."]
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_translate_new_track_keeps_timeline_duration_exact():
    """Dịch xong ra track mới trên timeline có clip 25s không làm kéo dài track thành 60s hay +1s."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QWidget
    from src.core.types import SubtitleBlock
    from src.ui.components.media_studio_panel import MediaStudioPanel
    from src.ui.components.translate_controller import TranslateController
    from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

    app = QApplication.instance() or QApplication([])
    studio = MediaStudioPanel()
    vm = ScriptEditorViewModel()
    win = QWidget()
    try:
        seq = studio.timeline_sequence
        seq.audio_main.clips = [{"path": "demo.mp4", "start_ms": 0, "end_ms": 25000}]
        canvas = studio.audio_station.timeline_canvas
        canvas.set_duration(25000)
        vm.load_blocks_direct([SubtitleBlock("00:00:22,000", "00:00:24,600", "Hello world")], "demo")

        win.media_studio = studio
        win.script_editor_panel = SimpleNamespace(vm=vm, commit_pending_edits=lambda: None)
        ctrl = TranslateController(win)
        result = SimpleNamespace(texts=["Xin chào thế giới"], failed=[])
        ctrl._create_new_caption_track(
            [0],
            [("00:00:22,000", "00:00:24,600", "Hello world")],
            result,
            "vi",
            "Tiếng Việt",
            src_track=seq.caption_main,
        )
        assert canvas.duration_ms == 25000
    finally:
        win.close()
        win.deleteLater()
        studio.close()
        studio.deleteLater()
        app.processEvents()


def test_llm_api_offline_auto_fallback_sync_and_stream(monkeypatch):
    import json
    import queue
    import httpx
    import pytest
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService

    # 1. Mock local_llm có sẵn model trên đĩa -> khởi động endpoint 127.0.0.1 giả lập
    monkeypatch.setattr(local_llm, "is_available", lambda mid=None: True)
    monkeypatch.setattr(local_llm, "ensure_running", lambda mid=None: ("http://127.0.0.1:59999/v1", "local-key"))

    calls = []

    class _Resp:
        def __init__(self, status_code=200, json_data=None, lines=None):
            self.status_code = status_code
            self._json = json_data or {}
            self._lines = lines or []
            self.text = ""

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

        def iter_lines(self):
            return iter(self._lines)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _Client:
        def __init__(self, *args, **kwargs):
            self.is_closed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            calls.append(("sync", url, kwargs.get("json")))
            if "api.openai.com" in url:
                raise httpx.ConnectError("Offline")
            return _Resp(200, {"choices": [{"message": {"content": "Local sync OK"}}]})

        def stream(self, method, url, **kwargs):
            calls.append(("stream", url, kwargs.get("json")))
            if "api.openai.com" in url:
                raise httpx.ConnectError("Offline")
            payload = "data: " + json.dumps({"choices": [{"delta": {"content": "Local stream OK"}}]})
            return _Resp(200, lines=[payload, "data: [DONE]"])

    monkeypatch.setattr(httpx, "Client", _Client)
    LLMAPIService._sync_client = None

    # Sync fallback
    out = LLMAPIService.fetch_ai_sync(
        "https://api.openai.com/v1", "sk-test", "gpt-4o-mini", "sys", "hello"
    )
    assert out == "Local sync OK"
    assert calls[0][1].startswith("https://api.openai.com")
    assert calls[1][1].startswith("http://127.0.0.1:59999")

    # Stream fallback
    q = queue.Queue()
    LLMAPIService.fetch_ai_stream("https://api.openai.com/v1", "sk-test", "gpt-4o-mini", "hello", True, q)
    tokens = []
    while True:
        item = q.get()
        if item is None:
            break
        tokens.append(item)
    assert "".join(tokens) == "Local stream OK"

    # 2. Khi chưa tải model local -> giữ nguyên lỗi kết nối rõ ràng
    monkeypatch.setattr(local_llm, "is_available", lambda mid=None: False)
    LLMAPIService._sync_client = None
    with pytest.raises(RuntimeError, match="Không kết nối được"):
        LLMAPIService.fetch_ai_sync("https://api.openai.com/v1", "sk-test", "gpt-4o-mini", "sys", "hello")


def test_probe_llm_and_stt_api_discover_models(monkeypatch):
    import httpx
    from src.engines import remote_speech_engine as rse
    from src.services.llm_api_service import LLMAPIService

    class _ProbeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class _ProbeClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            if "11434" in url:
                return _ProbeResp(200, {"data": [{"id": "qwen2.5:7b"}, {"id": "llama3.1"}]})
            if "groq.com" in url:
                return _ProbeResp(200, {"data": [{"id": "llama-3.3-70b"}, {"id": "whisper-large-v3-turbo"}]})
            if "deepgram.com" in url:
                return _ProbeResp(403, {})
            return _ProbeResp(401, {})

    monkeypatch.setattr(httpx, "Client", _ProbeClient)

    ok_ol, _msg_ol, mods_ol = LLMAPIService.probe_llm_api_connection(
        provider_id="ollama",
        base_url="http://localhost:11434/v1",
        model_name="llama3.1",
        api_key="",
    )
    assert ok_ol is True and mods_ol == ["qwen2.5:7b", "llama3.1"]

    ok_gq, _msg_gq, mods_gq = rse.probe_stt_api_connection(
        provider_id="groq",
        base_url="https://api.groq.com/openai/v1",
        model_name="whisper-large-v3-turbo",
        api_key="gsk-ok",
    )
    assert ok_gq is True and mods_gq == ["whisper-large-v3-turbo"]

    ok_dg, msg_dg, _mods_dg = rse.probe_stt_api_connection(
        provider_id="deepgram",
        base_url="https://api.deepgram.com/v1",
        model_name="nova-3",
        api_key="dg-scoped",
    )
    assert ok_dg is False and "403" in msg_dg

    ok_gem, _msg_gem, _mods_gem = LLMAPIService.probe_llm_api_connection(
        provider_id="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model_name="gemini-2.5-flash",
        api_key="AIza-bad",
    )
    assert ok_gem is False


def test_hard_delete_models_wipes_readonly_part_and_empty_dirs(tmp_path, monkeypatch):
    """Kiểm tra xóa cứng STT/VAD/MMS/LLM: xóa tệp chỉ đọc, tệp .part/.tmp, runtime LLM cuối cùng và thư mục cha rỗng."""
    import stat
    from src.engines import model_manager as mm
    from src.services import local_llm
    from src.core.types import RuntimePaths

    models_root = tmp_path / "mô hình Tiếng Việt"
    whisper_dir = models_root / "ctranslate2" / "Whisper" / "small"
    whisper_dir.mkdir(parents=True)
    ro_file = whisper_dir / "model.bin"
    ro_file.write_bytes(b"weights")
    os.chmod(ro_file, stat.S_IREAD)
    (whisper_dir.parent / "small.part").write_bytes(b"partial")

    assert mm.delete_stt_model("whisper-small", models_dir=str(models_root)) is True
    assert not whisper_dir.exists()
    assert not (whisper_dir.parent / "small.part").exists()
    assert not (models_root / "ctranslate2").exists()
    assert models_root.exists()  # Không bao giờ xóa nhầm thư mục gốc models

    # VAD & Aligner
    vad_dir = models_root / mm.get_vad_model_spec("silero")["subdir"]
    vad_dir.mkdir(parents=True)
    (vad_dir / "silero_vad.onnx").write_bytes(b"v")
    assert mm.delete_vad_model("silero", models_dir=str(models_root)) is True
    assert not (models_root / "vad").exists()

    # Local LLM: xóa model cuối cùng phải dọn luôn llama-server runtime và thư mục llm/
    monkeypatch.setattr(RuntimePaths, "detect", staticmethod(lambda: RuntimePaths(base_dir=str(tmp_path), model_dir=str(models_root))))
    llm_base = models_root / "llm"
    rt_dir = llm_base / "runtime"
    rt_dir.mkdir(parents=True)
    (rt_dir / "llama-server.exe").write_bytes(b"exe")
    gguf = llm_base / local_llm.MODEL_FILENAME
    gguf.write_bytes(b"gguf")
    (llm_base / (local_llm.MODEL_FILENAME + ".part")).write_bytes(b"part")

    assert local_llm.delete_model("gemma-4-e2b") is True
    assert not gguf.exists()
    assert not rt_dir.exists()
    assert not llm_base.exists()


def test_tts_model_store_framework_linking_hard_delete_and_settings_tab(tmp_path, monkeypatch):
    """Kiểm tra khung Piper TTS: tương thích settings cũ, liên kết ngoài, xóa cứng cục bộ & mở/lưu tab Cài đặt."""
    import json
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettingsManager
    from src.core.types import RuntimePaths
    from src.services import tts_model_store as tts
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, AI_PAGE_INDEX

    models_root = tmp_path / "kho mô hình"
    monkeypatch.setattr(RuntimePaths, "detect", staticmethod(lambda: RuntimePaths(base_dir=str(tmp_path), model_dir=str(models_root))))

    # Tạo 1 giọng Tiếng Việt cục bộ + 1 giọng Tiếng Trung (pinyin + g2pW) + 1 runtime giả lập
    rt = models_root / "tts" / "piper" / "runtime" / "piper_tts"
    (rt / "espeak-ng-data").mkdir(parents=True)
    (rt / "voice.py").write_text("# stub", encoding="utf-8")
    g2pw = models_root / "tts" / "piper" / "g2pW"
    g2pw.mkdir(parents=True)
    (g2pw / "g2pw.onnx").write_bytes(b"g2pw")

    for vid, ptype in [("vi_VN-vais1000-medium", "espeak"), ("zh_CN-huayan-medium", "pinyin")]:
        vd = models_root / "tts" / "piper" / "voices" / vid
        vd.mkdir(parents=True)
        (vd / f"{vid}.onnx").write_bytes(b"onnx")
        (vd / f"{vid}.onnx.json").write_text(json.dumps({"phoneme_type": ptype}), encoding="utf-8")

    # Thư mục liên kết ngoài trên đường dẫn tiếng Việt có dấu + khoảng trắng
    ext_dir = tmp_path / "Ổ đĩa ngoài" / "Giọng Piper Tùy Chỉnh"
    ext_dir.mkdir(parents=True)
    (ext_dir / "en_CUSTOM-test.onnx").write_bytes(b"ext")
    (ext_dir / "en_CUSTOM-test.onnx.json").write_text("{}", encoding="utf-8")

    ok_link, cnt_link = tts.validate_linked_voice_dir(str(ext_dir))
    assert ok_link is True and cnt_link == 1
    linked = tts.link_voice_dir(str(ext_dir), [])
    voices = tts.list_voices(linked_dirs=linked)
    by_id = {v["id"]: v for v in voices}
    assert by_id["vi_VN-vais1000-medium"]["status"] == "local"
    assert by_id["en_CUSTOM-test"]["status"] == "linked"

    # Xóa cứng giọng Trung -> dọn g2pW nhưng giữ nguyên runtime (vì còn giọng Việt)
    assert tts.delete_voice("zh_CN-huayan-medium") is True
    assert not g2pw.exists()
    assert tts.is_runtime_available() is True
    # Xóa cứng giọng Việt cuối cùng -> dọn sạch cả thư mục piper/runtime; thư mục liên kết ngoài VẪN CÒN NGUYÊN
    assert tts.delete_voice("vi_VN-vais1000-medium") is True
    assert not (models_root / "tts" / "piper").exists()
    assert (ext_dir / "en_CUSTOM-test.onnx").exists()

    # Kiểm tra tương thích settings cũ thiếu tts_config + giao diện tab Giọng đọc (TTS)
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    cfg_file = tmp_path / "system_settings.json"
    cfg_file.write_text(json.dumps({"theme_mode": "light"}), encoding="utf-8")
    try:
        mgr.config_path = str(cfg_file)
        mgr.reload()
        assert mgr.settings.tts_config["engine"] == "piper"

        _app = QApplication.instance() or QApplication([])
        dlg = SystemSettingsDialog(start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
        try:
            assert dlg.seg_ai_type.group.button(4) is not None
            dlg._switch_ai_type(4)
            dlg._tts_linked_dirs = list(linked)
            dlg._repopulate_tts_voices("en_CUSTOM-test")
            dlg._action_save()
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
            assert saved["tts_config"]["voice_id"] == "en_CUSTOM-test"
            assert saved["tts_config"]["linked_dirs"] == linked
        finally:
            dlg.close()
            dlg.deleteLater()
            _app.processEvents()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_piper_concurrent_runtime_and_voice_download_no_winerror2(tmp_path, monkeypatch):
    """Nhiều luồng cùng tải runtime Piper / giọng đọc không được va chạm `.part` gây [WinError 2]."""
    import io
    import threading
    import urllib.request
    import zipfile
    from src.services import tts_model_store as tts

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("piper_tts/voice.py", "# runtime")
        zf.writestr("piper_tts/espeak-ng-data/phontab", b"data")
    wheel_bytes = buf.getvalue()
    fetch_calls = {"wheel": 0, "file": 0}
    cnt_lock = threading.Lock()

    class _FakeResp:
        def __init__(self, payload: bytes):
            self._stream = io.BytesIO(payload)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self, n: int = -1):
            return self._stream.read(n)

    def _fake_urlopen(req, timeout=60):
        url = getattr(req, "full_url", str(req))
        with cnt_lock:
            if url == tts.PIPER_WHEEL_URL:
                fetch_calls["wheel"] += 1
                return _FakeResp(wheel_bytes)
            fetch_calls["file"] += 1
        return _FakeResp(b"{}" if url.endswith(".onnx.json?download=true") else b"ONNXDATA")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    models_root = tmp_path / "Script Extractor tiếng Việt"
    # Giả lập cả thư mục staging cũ bị kẹt trên đĩa trước đó
    (models_root / "tts" / "piper" / "runtime.part").mkdir(parents=True, exist_ok=True)

    barrier = threading.Barrier(4)
    errors: list[str] = []

    def _worker():
        barrier.wait()
        try:
            tts.download_voice(model_id="vi_VN-vais1000-medium", models_dir=str(models_root))
        except Exception as ex:
            errors.append(repr(ex))

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert fetch_calls["wheel"] == 1
    assert fetch_calls["file"] == 2
    assert tts.is_runtime_available(str(models_root)) is True
    assert tts.voice_missing_bytes("vi_VN-vais1000-medium", models_dir=str(models_root)) == 0
    assert not list((models_root / "tts" / "piper").glob("runtime.part*"))

    # Hủy trước khi tải phải ném TtsDownloadCancelled và không để lại tệp staging
    ev = threading.Event()
    ev.set()
    try:
        tts._install_runtime_if_missing(models_dir=str(tmp_path / "cancelled"), cancel_event=ev)
        assert False, "Phải ném TtsDownloadCancelled khi bị hủy"
    except tts.TtsDownloadCancelled:
        pass

    # Đường dẫn đích trống phải báo ValueError rõ ràng
    try:
        tts._download_file_atomic("https://example.com/a.onnx", "")
        assert False, "Phải ném ValueError khi dest_path trống"
    except ValueError:
        pass


