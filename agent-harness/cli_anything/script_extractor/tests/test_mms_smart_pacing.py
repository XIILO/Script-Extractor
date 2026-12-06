# -*- coding: utf-8 -*-
"""Unit tests cho luồng Smart Pacing tối ưu riêng mốc từ MMS-300M."""
from __future__ import annotations

import numpy as np

from src.audio.envelope import AcousticEnvelope
from src.core.types import SubtitleBlock, Word
from src.processors.acoustic_aligner import AcousticAligner


def _w(text: str, start: float, end: float) -> Word:
    return Word(start=start, end=end, word=text)


def _make_envelope(
    duration_sec: float,
    speech_spans: list[tuple[float, float, float]],
    *,
    noise_level: float = 0.005,
    hop_sec: float = 0.010,
    vad_speech_spans: list[tuple[float, float]] | None = None,
) -> AcousticEnvelope:
    """Dựng AcousticEnvelope nhân tạo (10ms/frame) với các khoảng phát âm + sườn đi xuống."""
    n_frames = max(20, int(round(duration_sec / hop_sec)) + 1)
    rms = np.full(n_frames, noise_level, dtype=np.float32)
    for s_t, e_t, amp in speech_spans:
        i0 = max(0, int(round(s_t / hop_sec)))
        i1 = min(n_frames, int(round(e_t / hop_sec)) + 1)
        rms[i0:i1] = np.maximum(rms[i0:i1], amp)
    env = AcousticEnvelope(rms=rms, hop_sec=hop_sec, duration_sec=duration_sec, noise_floor=noise_level)
    if vad_speech_spans is not None:
        vad = np.full(n_frames, 0.05, dtype=np.float32)
        for s_t, e_t in vad_speech_spans:
            i0 = max(0, int(round(s_t / hop_sec)))
            i1 = min(n_frames, int(round(e_t / hop_sec)) + 1)
            vad[i0:i1] = 0.92
        env.vad_probs = vad
        env.vad_hop_sec = hop_sec
    return env


def test_mms_tail_follows_downward_energy_slope_without_crossing_next_word():
    # Từ "rồi" có xung CTC [0.50, 0.70], đuôi nguyên âm giảm dần tới đáy tại 0.78s, từ sau bắt đầu ở 1.25s
    spans = [
        (0.10, 0.48, 0.25),
        (0.50, 0.70, 0.25),
        (0.71, 0.74, 0.16),  # sườn đi xuống
        (0.75, 0.77, 0.09),  # vẫn trên floor (0.005 + 0.28 * 0.245 = 0.0736)
        # 0.78..1.24 là sàn lặng 0.005
        (1.25, 1.90, 0.25),
    ]
    env = _make_envelope(2.2, spans)
    words = [
        _w("làm", 0.10, 0.28),
        _w("xong", 0.30, 0.48),
        _w("rồi", 0.50, 0.70),
        _w("tiếp", 1.25, 1.45),
        _w("theo", 1.47, 1.68),
        _w("nha", 1.70, 1.90),
    ]
    blk = SubtitleBlock.from_seconds(
        0.10, 2.00, "làm xong rồi tiếp theo nha", words=words, words_source="mms",
    )

    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts] == ["làm xong rồi", "tiếp theo nha"]
    # End của cụm 1 trượt đúng theo sườn đi xuống tới ~0.78s (không cụt ở 0.70s, không lấn sang 1.25s)
    assert 760 <= parts[0].end_ms <= 810
    # Start của cụm 2 neo đúng mốc MMS của "tiếp" (1250ms)
    assert parts[1].start_ms == 1250


def test_mms_close_exclamation_merges_but_far_exclamation_splits():
    # Case 1: "...xong rồi [90ms] đó" -> GẦN (< 220ms) -> gộp vào cụm trước
    env_close = _make_envelope(2.0, [
        (0.10, 0.90, 0.25),
        (0.99, 1.15, 0.22),
    ])
    w_close = [
        _w("làm", 0.10, 0.35),
        _w("xong", 0.37, 0.62),
        _w("rồi", 0.64, 0.90),
        _w("đó", 0.99, 1.15),
    ]
    b_close = SubtitleBlock.from_seconds(
        0.10, 1.20, "làm xong rồi đó", words=w_close, words_source="mms",
    )
    res_close = AcousticAligner.split_block_by_smart_pacing(b_close, env_close, min_dwell_sec=0.080)
    assert [p.text for p in res_close] == ["làm xong rồi đó"]

    # Case 2: "...như vậy [100ms] thấy chưa" -> GẦN (< 220ms, 2 từ ngắn) -> gộp vào cụm trước
    env_tag_close = _make_envelope(2.2, [
        (0.10, 0.90, 0.25),
        (1.00, 1.32, 0.22),
    ])
    w_tag = [
        _w("nó", 0.10, 0.32),
        _w("như", 0.34, 0.58),
        _w("vậy", 0.60, 0.90),
        _w("thấy", 1.00, 1.14),
        _w("chưa", 1.16, 1.32),
    ]
    b_tag = SubtitleBlock.from_seconds(
        0.10, 1.40, "nó như vậy thấy chưa", words=w_tag, words_source="mms",
    )
    res_tag_close = AcousticAligner.split_block_by_smart_pacing(b_tag, env_tag_close, min_dwell_sec=0.080)
    assert [p.text for p in res_tag_close] == ["nó như vậy thấy chưa"]

    # Case 3: "...xong rồi [450ms] Đó" -> XA (>= 350ms) -> tách độc lập, không bị gộp ngược
    env_far = _make_envelope(2.2, [
        (0.10, 0.90, 0.25),
        (1.35, 1.55, 0.25),
    ])
    w_far = [
        _w("làm", 0.10, 0.35),
        _w("xong", 0.37, 0.62),
        _w("rồi", 0.64, 0.90),
        _w("Đó", 1.35, 1.55),
    ]
    b_far = SubtitleBlock.from_seconds(
        0.10, 1.65, "làm xong rồi Đó", words=w_far, words_source="mms",
    )
    res_far = AcousticAligner.split_block_by_smart_pacing(b_far, env_far, min_dwell_sec=0.080)
    assert [p.text for p in res_far] == ["làm xong rồi", "Đó"]
    assert res_far[1].start_ms == 1350


def test_mms_leading_exclamation_merges_right_not_backward():
    # "...rất đẹp [460ms] Ồ [90ms] hay quá đi" -> "Ồ" gần bên phải hơn, không được kéo lùi qua khoảng lặng 460ms
    env = _make_envelope(3.0, [
        (0.10, 0.90, 0.25),
        (1.36, 1.50, 0.24),
        (1.59, 2.35, 0.25),
    ])
    words = [
        _w("trời", 0.10, 0.35),
        _w("rất", 0.37, 0.62),
        _w("đẹp", 0.64, 0.90),
        _w("Ồ", 1.36, 1.50),
        _w("hay", 1.59, 1.82),
        _w("quá", 1.84, 2.08),
        _w("đi", 2.10, 2.35),
    ]
    blk = SubtitleBlock.from_seconds(
        0.10, 2.40, "trời rất đẹp Ồ hay quá đi", words=words, words_source="mms",
    )
    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts] == ["trời rất đẹp", "Ồ hay quá đi"]
    assert parts[1].start_ms == 1360


def test_mms_connector_protected_on_short_dip_but_splits_on_real_pause():
    # Từ nối "nhưng": ngập ngừng ngắn 100ms thì giữ dính; dừng thật 450ms thì phải tách cứng
    env_short = _make_envelope(2.5, [
        (0.10, 0.90, 0.25),
        (1.00, 1.80, 0.25),
    ])
    w_short = [
        _w("tôi", 0.10, 0.35),
        _w("thích", 0.37, 0.62),
        _w("nhưng", 0.64, 0.90),
        _w("hơi", 1.00, 1.25),
        _w("đắt", 1.27, 1.52),
        _w("quá", 1.54, 1.80),
    ]
    b_short = SubtitleBlock.from_seconds(
        0.10, 1.85, "tôi thích nhưng hơi đắt quá", words=w_short, words_source="mms",
    )
    res_short = AcousticAligner.split_block_by_smart_pacing(b_short, env_short, min_dwell_sec=0.080, protect_connectors=True)
    assert [p.text for p in res_short] == ["tôi thích nhưng hơi đắt quá"]

    env_long = _make_envelope(2.8, [
        (0.10, 0.90, 0.25),
        (1.36, 2.15, 0.25),
    ])
    w_long = [
        _w("tôi", 0.10, 0.35),
        _w("thích", 0.37, 0.62),
        _w("nhưng", 0.64, 0.90),
        _w("hơi", 1.36, 1.60),
        _w("đắt", 1.62, 1.88),
        _w("quá", 1.90, 2.15),
    ]
    b_long = SubtitleBlock.from_seconds(
        0.10, 2.20, "tôi thích nhưng hơi đắt quá", words=w_long, words_source="mms",
    )
    res_long = AcousticAligner.split_block_by_smart_pacing(b_long, env_long, min_dwell_sec=0.080, protect_connectors=True)
    assert [p.text for p in res_long] == ["tôi thích nhưng", "hơi đắt quá"]
    assert res_long[1].start_ms == 1360


def test_mms_respects_user_min_dwell_threshold_on_medium_pause():
    # Đáy nghỉ thật 150ms giữa 2 vế 3 từ (bản cũ v2.1.24 bị edge_cost +65 chặn nên gộp!)
    env = _make_envelope(2.5, [
        (0.10, 0.90, 0.25),
        (1.05, 1.85, 0.25),
    ])
    words = [
        _w("hôm", 0.10, 0.35),
        _w("nay", 0.37, 0.62),
        _w("nắng", 0.64, 0.90),
        _w("ngày", 1.05, 1.30),
        _w("mai", 1.32, 1.57),
        _w("mưa", 1.59, 1.85),
    ]
    blk = SubtitleBlock.from_seconds(
        0.10, 1.90, "hôm nay nắng ngày mai mưa", words=words, words_source="mms",
    )
    # Với min_dwell=80ms -> tách đúng 2 vế
    parts_80 = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts_80] == ["hôm nay nắng", "ngày mai mưa"]
    # Với min_dwell=200ms -> 150ms < 200ms -> giữ nguyên 1 khối
    parts_200 = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.200)
    assert [p.text for p in parts_200] == ["hôm nay nắng ngày mai mưa"]


def test_mms_splits_through_loud_bgm_using_vad_probs():
    # Nhạc nền dày (RMS luôn >= 0.18 không tụt về sàn) nhưng FireRedVAD thấy ngừng nói 400ms
    env = _make_envelope(
        2.5,
        speech_spans=[(0.0, 2.5, 0.20)],
        noise_level=0.18,
        vad_speech_spans=[(0.10, 0.90), (1.30, 2.00)],
    )
    words = [
        _w("nhạc", 0.10, 0.35),
        _w("rất", 0.37, 0.62),
        _w("to", 0.64, 0.90),
        _w("nhưng", 1.30, 1.52),
        _w("vẫn", 1.54, 1.76),
        _w("nghe", 1.78, 2.00),
    ]
    blk = SubtitleBlock.from_seconds(
        0.10, 2.10, "nhạc rất to nhưng vẫn nghe", words=words, words_source="mms",
    )
    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts] == ["nhạc rất to", "nhưng vẫn nghe"]
    assert parts[1].start_ms == 1300


def test_mms_two_word_block_with_clear_pause_splits_cleanly():
    # Bản cũ v2.1.24 bỏ qua mọi đoạn <= 2 từ; với MMS khi có khoảng lặng rõ 450ms thì phải tách
    env = _make_envelope(1.5, [(0.10, 0.35, 0.25), (0.80, 1.05, 0.25)])
    words = [_w("Không", 0.10, 0.35), _w("được", 0.80, 1.05)]
    blk = SubtitleBlock.from_seconds(0.10, 1.10, "Không được", words=words, words_source="mms")
    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts] == ["Không", "được"]
    assert parts[1].start_ms == 800


def test_mms_long_continuous_run_uses_dp_soft_split_at_comma():
    # 16 từ nói liền không nghỉ lớn (> 14 từ) có dấu phẩy ở giữa -> tầng 3 DP chẻ mềm tại dấu phẩy
    toks = [
        "hôm", "nay", "chúng", "ta", "sẽ", "cùng", "nhau", "xem,",
        "cách", "tối", "ưu", "toàn", "bộ", "hệ", "thống", "này",
    ]
    words = []
    t = 0.10
    for tok in toks:
        words.append(_w(tok, round(t, 3), round(t + 0.18, 3)))
        t += 0.21  # khe 30ms < min_dwell 80ms -> nói liền mạch
    env = _make_envelope(t + 0.2, [(0.10, t, 0.25)])
    blk = SubtitleBlock.from_seconds(0.10, t, " ".join(toks), words=words, words_source="mms")
    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert len(parts) == 2
    assert parts[0].text.endswith("xem,")
    assert parts[1].text.startswith("cách")
    assert parts[0].end_ms <= parts[1].start_ms


def test_mms_tail_follow_toggle_and_custom_short_merge_hard_gap():
    spans = [
        (0.10, 0.70, 0.25),
        (0.71, 0.77, 0.12),  # đuôi đi xuống tới 0.78s
        (0.95, 1.12, 0.24),  # mảnh 1 từ "đó" cách đuôi 170ms
    ]
    env = _make_envelope(1.5, spans)
    words = [
        _w("làm", 0.10, 0.30),
        _w("xong", 0.32, 0.50),
        _w("rồi", 0.52, 0.70),
        _w("đó", 0.95, 1.12),
    ]
    blk = SubtitleBlock.from_seconds(0.10, 1.20, "làm xong rồi đó", words=words, words_source="mms")

    # short_merge_gap=220ms -> 170ms < 220ms -> gộp
    merged = AcousticAligner.split_block_by_smart_pacing(
        blk, env, min_dwell_sec=0.080, short_merge_gap_sec=0.220, hard_gap_sec=0.350,
    )
    assert [p.text for p in merged] == ["làm xong rồi đó"]

    # short_merge_gap=0 (tắt gộp) + mms_tail_follow=False -> tách riêng và giữ đúng mốc đuôi MMS gốc 700ms
    raw_split = AcousticAligner.split_block_by_smart_pacing(
        blk, env, min_dwell_sec=0.080, short_merge_gap_sec=0.0, hard_gap_sec=0.350, mms_tail_follow=False,
    )
    assert [p.text for p in raw_split] == ["làm xong rồi", "đó"]
    assert raw_split[0].end_ms == 700
    assert raw_split[1].start_ms == 950


def test_mms_rechunk_blocks_preserves_offset_and_auto_snap(tmp_path):
    import wave
    from src.services.subtitle_document_service import SubtitleDocumentService

    # Tạo WAV 2.5s có 2 cụm âm tách biệt bởi khoảng lặng 450ms (0.75s..1.20s)
    sr = 16000
    t = np.linspace(0, 2.5, int(sr * 2.5), endpoint=False)
    sig = np.zeros_like(t, dtype=np.float32)
    sig[int(0.10 * sr):int(0.75 * sr)] = 0.4 * np.sin(2 * np.pi * 300 * t[int(0.10 * sr):int(0.75 * sr)])
    sig[int(1.20 * sr):int(1.90 * sr)] = 0.4 * np.sin(2 * np.pi * 300 * t[int(1.20 * sr):int(1.90 * sr)])
    wav_path = tmp_path / "mms_offset_snap.wav"
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((sig * 32767).astype(np.int16).tobytes())

    words = [
        _w("làm", 0.10, 0.30),
        _w("xong", 0.32, 0.50),
        _w("rồi", 0.52, 0.70),
        _w("tiếp", 1.20, 1.42),
        _w("theo", 1.44, 1.66),
        _w("nhé", 1.68, 1.90),
    ]
    blk = SubtitleBlock.from_seconds(
        0.10, 1.95, "làm xong rồi tiếp theo nhé", words=words, words_source="mms",
    )

    # 1. Offset start/end (-30ms / +60ms), tắt auto_snap -> cả 2 khối đều dịch offset đúng và không chồng lấn
    out_off, _, _ = SubtitleDocumentService.rechunk_blocks(
        [blk], [str(wav_path)],
        method="smart", pause_ms=80, energy_drop_ratio=0.50,
        use_mms_align=False, mms_tail_follow=False,
        short_merge_gap_ms=220, hard_gap_ms=350,
        offset_start_ms=-30, offset_end_ms=60, auto_snap=False,
    )
    assert [b.text for b in out_off] == ["làm xong rồi", "tiếp theo nhé"]
    assert out_off[0].start_ms == 70 and out_off[0].end_ms == 760
    assert out_off[1].start_ms == 1170 and out_off[1].end_ms == 1960

    # 2. Bật auto_snap (mode='out', gap=800ms) -> đuôi khối 1 tự kéo khít tới đầu khối 2 (1200ms)
    out_snap, _, _ = SubtitleDocumentService.rechunk_blocks(
        [blk], [str(wav_path)],
        method="smart", pause_ms=80, energy_drop_ratio=0.50,
        use_mms_align=False, mms_tail_follow=True,
        short_merge_gap_ms=220, hard_gap_ms=350,
        offset_start_ms=0, offset_end_ms=0,
        auto_snap=True, snap_gap_ms=800, snap_mode="out",
    )
    assert [b.text for b in out_snap] == ["làm xong rồi", "tiếp theo nhé"]
    assert out_snap[1].start_ms == 1200
    assert out_snap[0].end_ms == out_snap[1].start_ms


def test_rechunk_settings_ui_and_summary_include_mms_phrasing(tmp_path):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettingsManager
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, RECHUNK_PAGE_INDEX
    from src.ui.panels.scripteditor.rechunk_dialog import format_rechunk_summary

    _app = QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "sys_mms_ui.json")
        mgr.reset_to_defaults()
        dlg = SystemSettingsDialog(start_page=RECHUNK_PAGE_INDEX)
        try:
            dlg._ensure_page_built(RECHUNK_PAGE_INDEX)
            assert dlg.spin_rc_short_merge.value() == 220
            assert dlg.spin_rc_hard_gap.value() == 350
            assert dlg.chk_rc_mms_tail.isChecked() is True

            dlg.spin_rc_short_merge.setValue(180)
            dlg.spin_rc_hard_gap.setValue(420)
            dlg.chk_rc_mms_tail.setChecked(False)
            dlg._action_save()
        finally:
            dlg.close()

        rc = mgr.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
        assert rc["short_merge_gap_ms"] == 180
        assert rc["hard_gap_ms"] == 420
        assert rc["mms_tail_follow"] is False

        _title, detail = format_rechunk_summary(rc)
        assert "Gộp ngắn <180ms" in detail
        assert "Tách cứng ≥420ms" in detail
        assert "Đuôi MMS gốc" in detail
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


