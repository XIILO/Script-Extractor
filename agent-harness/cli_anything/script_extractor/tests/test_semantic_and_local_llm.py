# -*- coding: utf-8 -*-
"""Unit test chuyên biệt cho LLM tích hợp sẵn (local_llm), Rechunk ngữ nghĩa (semantic_rechunker)
và hook tự sửa chính tả / nạp sẵn model của MainWindow."""
from __future__ import annotations

from types import SimpleNamespace


def test_local_llm_models_keep_alive_and_prewarm(monkeypatch):
    from src.services import local_llm

    # 1. Đủ 3 model tích hợp và fallback an toàn khi id lạ
    specs = local_llm.list_builtin_models()
    assert [s["id"] for s in specs] == ["gemma-4-e2b", "qwen3.5-4b-q4", "qwen3.5-2b-q4"]
    assert local_llm.get_model_spec("unknown-id")["id"] == local_llm.DEFAULT_MODEL_ID

    # 2. prewarm_async bỏ qua khi thiếu file model hoặc đang tải
    monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 1024)
    monkeypatch.setattr(local_llm, "is_downloading", lambda: False)
    assert local_llm.prewarm_async("qwen3.5-2b-q4") is False

    monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 0)
    monkeypatch.setattr(local_llm, "is_downloading", lambda: True)
    assert local_llm.prewarm_async("qwen3.5-2b-q4") is False

    # 3. Khi đã đủ tệp và không tải: prewarm_async gọi ensure_running đúng model và báo on_done(True)
    called, results = [], []
    done_ev = __import__("threading").Event()
    monkeypatch.setattr(local_llm, "is_downloading", lambda: False)
    monkeypatch.setattr(
        local_llm,
        "ensure_running",
        lambda mid=None: (called.append(mid), ("http://127.0.0.1:9922/v1", "k"))[1],
    )
    ok = local_llm.prewarm_async(
        "qwen3.5-4b-q4",
        on_done=lambda status: (results.append(status), done_ev.set()),
    )
    assert ok is True
    assert done_ev.wait(timeout=3.0)
    assert called == ["qwen3.5-4b-q4"] and results == [True]

    # 4. set_idle_keep_alive(True) huỷ timer tự tắt; False tạo timer nếu tiến trình đang chạy
    fake_proc = SimpleNamespace(poll=lambda: None, kill=lambda: None, wait=lambda: None)
    orig_proc = local_llm._proc
    orig_keep = local_llm._keep_warm
    orig_timer = local_llm._idle_timer
    try:
        local_llm._proc = fake_proc
        local_llm.set_idle_keep_alive(False)
        assert local_llm._keep_warm is False and local_llm._idle_timer is not None
        local_llm.set_idle_keep_alive(True)
        assert local_llm._keep_warm is True and local_llm._idle_timer is None
    finally:
        if local_llm._idle_timer is not None:
            local_llm._idle_timer.cancel()
        local_llm._idle_timer = orig_timer
        local_llm._proc = orig_proc
        local_llm._keep_warm = orig_keep


def test_semantic_rechunker_indices_batches_and_dp_fallback(tmp_path, monkeypatch):
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock, Word
    from src.processors import semantic_rechunker
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService

    # 1. _parse_split_indices xử lý JSON chuẩn, thiếu số 0, lẫn chữ và chuỗi hỏng
    assert semantic_rechunker._parse_split_indices("Ket qua: [3, 7, 99]", 10) == [0, 3, 7]
    assert semantic_rechunker._parse_split_indices("0 4 8", 10) == [0, 4, 8]
    assert semantic_rechunker._parse_split_indices("", 1) == [0]

    # 2. _split_batches ưu tiên cắt tại khoảng nghỉ >= 0.6s
    words = []
    t = 0.0
    for i in range(150):
        words.append(Word(start=t, end=t + 0.15, word=f"tu{i}"))
        t += 0.85 if i == 90 else 0.18
    batches = semantic_rechunker._split_batches(words, target_batch_size=120)
    assert len(batches) == 2 and len(batches[0]) == 91

    # 3. load_llm_api_config tôn trọng translate_engine='provider' khi dùng API ngoài
    mgr = SystemSettingsManager()
    orig_settings = mgr.settings
    try:
        mgr.settings = SystemSettings(translate_engine="provider", translate_builtin_model="gemma-4-e2b")
        LLMAPIService.save_llm_config(
            base_dir=str(tmp_path),
            provider_id="openai",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
            api_key="sk-test",
        )
        url, model, key = semantic_rechunker.load_llm_api_config(str(tmp_path))
        assert url == "https://api.openai.com/v1" and model == "gpt-4o-mini" and key == "sk-test"

        # 4. rechunk_by_llm tự chẻ phụ bằng ChunkBuilder DP khi LLM trả khối vượt trần, giữ nguyên chữ & words_source='mms'
        monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 0)
        monkeypatch.setattr(
            LLMAPIService,
            "fetch_ai_sync",
            staticmethod(lambda **_kw: "[0]"),  # LLM không cắt -> khối 10 từ vượt max_words=4 -> kích hoạt ChunkBuilder DP
        )
        toks = ["hom", "nay", "troi", "dep", "chung", "ta", "cung", "nhau", "di", "hoc"]
        w_list = [Word(start=i * 0.4, end=i * 0.4 + 0.35, word=tk) for i, tk in enumerate(toks)]
        blk = SubtitleBlock.from_seconds(0.0, 4.0, " ".join(toks), words=w_list, words_source="mms")
        out = semantic_rechunker.rechunk_by_llm(
            [blk], max_words=4, max_chars_per_line=22, max_lines=1, base_dir=str(tmp_path)
        )
        assert len(out) >= 2
        assert [w.lower() for w in " ".join(b.text.replace("\n", " ") for b in out).split()] == toks
        assert all(b.words_source == "mms" for b in out)
    finally:
        mgr.settings = orig_settings


def test_main_window_auto_spellcheck_and_prewarm_hooks(monkeypatch):
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.core.types import SubtitleBlock
    from src.services import local_llm
    from src.ui.main_window import AppWindow

    mgr = SystemSettingsManager()
    orig_settings = mgr.settings
    try:
        # 1. _prewarm_local_llm_on_startup(force=True)
        mgr.settings = SystemSettings(
            translate_engine="builtin",
            translate_builtin_model="qwen3.5-2b-q4",
            keep_local_llm_warm=True,
        )
        kept, prewarmed = [], []
        monkeypatch.setattr(local_llm, "set_idle_keep_alive", lambda flag: kept.append(flag))
        monkeypatch.setattr(local_llm, "prewarm_async", lambda mid=None: (prewarmed.append(mid), True)[1])
        dummy = SimpleNamespace(_pending_auto_spellcheck_ranges=None)
        AppWindow._prewarm_local_llm_on_startup(dummy, force=True)
        assert kept == [True] and prewarmed == ["qwen3.5-2b-q4"]

        mgr.settings = SystemSettings(keep_local_llm_warm=False)
        AppWindow._prewarm_local_llm_on_startup(dummy, force=True)
        assert kept[-1] is False and len(prewarmed) == 1  # không nạp thêm

        # 2. _schedule_auto_spellcheck_after_generate & _on_rechunk_timeline_unlock lọc đúng dải & bỏ qua khi rechunk lỗi
        mgr.settings = SystemSettings(auto_spellcheck_after_generate=True)
        calls = []
        blocks = [
            SubtitleBlock("00:00:00,000", "00:00:01,000", "Header", is_metadata=True),
            SubtitleBlock("00:00:01,000", "00:00:02,000", "dong mot"),
            SubtitleBlock("00:00:03,000", "00:00:04,500", "dong hai"),
            SubtitleBlock("00:00:06,000", "00:00:07,000", "dong ba"),
        ]
        fake_win = SimpleNamespace(
            _pending_auto_spellcheck_ranges=None,
            task_manager=SimpleNamespace(is_running=False),
            media_studio=SimpleNamespace(set_timeline_edit_locked=lambda *_a: None),
            _active_plan=None,
            timeline_history=SimpleNamespace(commit=lambda: None),
            script_editor_panel=SimpleNamespace(vm=SimpleNamespace(blocks=blocks)),
            spellcheck_subtitles=lambda idxs, silent_unready=False: calls.append((idxs, silent_unready)),
        )
        fake_win._run_auto_spellcheck = lambda r=None: AppWindow._run_auto_spellcheck(fake_win, r)

        # Khi rechunk đang chạy -> đợi unlock không lỗi mới chạy đúng vùng giao [2500..5000]
        AppWindow._schedule_auto_spellcheck_after_generate(fake_win, rechunk_started=True, ranges=[(2500, 5000)])
        assert fake_win._pending_auto_spellcheck_ranges == [(2500, 5000)]
        AppWindow._on_rechunk_timeline_unlock(fake_win, 4, 4, "Lỗi âm thanh")
        assert calls == [] and fake_win._pending_auto_spellcheck_ranges is None  # lỗi rechunk -> huỷ auto spellcheck

        # Chạy trực tiếp _run_auto_spellcheck với range -> chỉ nhắm đúng chỉ số 2 (chứa 3000..4500), bỏ qua metadata & khối ngoài vùng
        AppWindow._run_auto_spellcheck(fake_win, ranges=[(2500, 5000)])
        assert calls == [({2}, True)]
    finally:
        mgr.settings = orig_settings


def test_local_llm_runtime_options_command_fallback_cancel_and_delete(tmp_path, monkeypatch):
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.services import local_llm

    mgr = SystemSettingsManager()
    orig_settings = mgr.settings
    try:
        # 1. Flash Attention off -> tự ép cache_type_v về f16; ubatch <= batch
        mgr.settings = SystemSettings(
            local_llm_config={
                "flash_attn": "off",
                "cache_type_k": "q8_0",
                "cache_type_v": "q4_0",
                "batch_size": 512,
                "ubatch_size": 1024,
                "gpu_mode": "gpu",
                "threads": 4,
                "threads_batch": 6,
            }
        )
        opts = local_llm.get_runtime_options()
        assert opts["cache_type_v"] == "f16" and opts["ubatch_size"] == 512
        cmd_gpu = local_llm.build_server_command(9999, "k", use_gpu=True, model_id="qwen3.5-2b-q4", runtime_opts=opts)
        cmd_cpu = local_llm.build_server_command(9999, "k", use_gpu=False, model_id="qwen3.5-2b-q4", runtime_opts=opts)
        assert "-ngl" in cmd_gpu and "99" in cmd_gpu and "--cache-ram" in cmd_gpu
        assert "-ngl" in cmd_cpu and "--device" in cmd_cpu and "none" in cmd_cpu

        # 2. _start fallback từ GPU sang CPU, và ném LocalLLMCancelled nếu bị stop() giữa lúc chờ
        monkeypatch.setattr(local_llm, "is_available", lambda _mid=None: True)
        spawns = []

        class _FakeProc:
            def __init__(self, alive=True):
                self._alive = alive
                self.killed = False
            def poll(self):
                return None if self._alive else 1
            def kill(self):
                self.killed = True
                self._alive = False
            def wait(self):
                return 0

        def _fake_spawn(use_gpu, model_id=None, runtime_opts=None):
            spawns.append((use_gpu, model_id))
            return _FakeProc(), f"http://127.0.0.1:{9100 if use_gpu else 9101}", "tok"

        monkeypatch.setattr(local_llm, "_spawn", _fake_spawn)
        monkeypatch.setattr(local_llm, "_wait_ready", lambda _p, root: root.endswith(":9101"))  # GPU fail -> CPU ok

        orig_proc = local_llm._proc
        orig_mid = local_llm._running_model_id
        orig_sig = local_llm._running_signature
        orig_ep = local_llm._endpoint
        try:
            local_llm._start("qwen3.5-2b-q4", opts)
            assert [u for u, _ in spawns] == [True, False]
            assert local_llm._running_model_id == "qwen3.5-2b-q4"

            # Khi signature đổi -> ensure_running khởi động lại thay vì dùng tiến trình cũ
            restarted = []
            with monkeypatch.context() as mp:
                mp.setattr(local_llm, "_start", lambda mid, o: restarted.append((mid, o["gpu_mode"])))
                local_llm.ensure_running("gemma-4-e2b")
            assert restarted == [("gemma-4-e2b", "gpu")]
        finally:
            local_llm._proc = orig_proc
            local_llm._running_model_id = orig_mid
            local_llm._running_signature = orig_sig
            local_llm._endpoint = orig_ep

        # 3. Cancel giữa _start
        monkeypatch.setattr(local_llm, "_spawn", lambda *_a, **_k: (_FakeProc(), "http://127.0.0.1:9102", "tok"))
        def _cancel_wait(_p, _r):
            local_llm._stop_count += 1
            return False
        monkeypatch.setattr(local_llm, "_wait_ready", _cancel_wait)
        try:
            local_llm._start("gemma-4-e2b", opts)
            assert False, "Phải báo LocalLLMCancelled khi bị stop() giữa chừng"
        except local_llm.LocalLLMCancelled:
            pass

        # 4. delete_model xoá cả file .gguf lẫn .part và dừng server đang giữ file
        fake_dir = tmp_path / "llm"
        fake_dir.mkdir()
        monkeypatch.setattr(local_llm, "llm_dir", lambda: str(fake_dir))
        gguf = fake_dir / local_llm.get_model_spec("qwen3.5-2b-q4")["filename"]
        part = fake_dir / (local_llm.get_model_spec("qwen3.5-2b-q4")["filename"] + ".part")
        gguf.write_bytes(b"123")
        part.write_bytes(b"45")
        assert local_llm.has_model_file("qwen3.5-2b-q4") is True
        assert local_llm.delete_model("qwen3.5-2b-q4") is True
        assert not gguf.exists() and not part.exists()
    finally:
        mgr.settings = orig_settings


def test_semantic_rechunker_edge_cases_and_controller_concurrent_edit(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QWidget
    from src.core.types import SubtitleBlock, Word
    from src.processors import semantic_rechunker
    from src.services import local_llm
    from src.services.llm_api_service import LLMAPIService
    from src.ui.components.translate_controller import TranslateController

    # 1. Single/empty block không gọi LLM; _blocks_to_words nội suy khi thiếu Word và giữ nguyên khi khớp
    empty_b = [SubtitleBlock.from_seconds(0.0, 1.0, "Mot")]
    assert semantic_rechunker.rechunk_by_llm(empty_b, base_dir=str(tmp_path)) == empty_b

    w_exact = [Word(start=0.2, end=0.5, word="Xin"), Word(start=0.6, end=1.0, word="chao")]
    b_exact = SubtitleBlock.from_seconds(0.2, 1.0, "Xin chao", words=w_exact)
    b_interp = SubtitleBlock.from_seconds(2.0, 5.0, "Mot hai ba")
    converted = semantic_rechunker._blocks_to_words([b_exact, b_interp])
    assert converted[0].start == 0.2 and converted[1].end == 1.0
    assert len(converted) == 5 and abs(converted[-1].end - 5.0) < 1e-6

    # 2. CJK compact trong rechunk_by_llm (nối không dấu cách)
    monkeypatch.setattr(local_llm, "missing_bytes", lambda _mid=None: 0)
    monkeypatch.setattr(local_llm, "ensure_running", lambda *_a, **_kw: ("http://127.0.0.1:0/v1", "local"))
    monkeypatch.setattr(LLMAPIService, "fetch_ai_sync", staticmethod(lambda **_kw: "[0, 3]"))
    cjk_words = [Word(start=i * 0.3, end=(i + 1) * 0.3, word=ch) for i, ch in enumerate("今天天气很好")]
    cjk_blk = SubtitleBlock.from_seconds(0.0, 1.8, "今天天气很好", words=cjk_words, words_source="mms")
    cjk_out = semantic_rechunker.rechunk_by_llm([cjk_blk], max_words=10, max_chars_per_line=18, max_lines=2, base_dir=str(tmp_path))
    assert len(cjk_out) == 2 and cjk_out[0].text == "今天天" and cjk_out[1].text == "气很好"

    # 3. TranslateController._replace_in_script không ghi đè khối user vừa tự sửa tay trong lúc chờ LLM
    QApplication.instance() or QApplication([])
    applied = []
    vm_blocks = [
        SubtitleBlock("00:00:00,000", "00:00:01,000", "user da sua tay roi"),  # khác 'goc 0'
        SubtitleBlock("00:00:01,000", "00:00:02,000", "goc 1"),
    ]
    win = QWidget()
    win.script_editor_panel = SimpleNamespace(
        vm=SimpleNamespace(blocks=vm_blocks),
        apply_block_texts=lambda ch: (applied.append(dict(ch)), True)[1],
    )
    ctl = TranslateController(win)
    ctl._replace_in_script(
        [0, 1],
        [("00:00:00,000", "00:00:01,000", "goc 0"), ("00:00:01,000", "00:00:02,000", "goc 1")],
        SimpleNamespace(texts=["dich 0", "dich 1"], failed=[]),
    )
    assert applied == [{1: "dich 1"}]  # bỏ qua khối 0 đã đổi trong lúc chờ
