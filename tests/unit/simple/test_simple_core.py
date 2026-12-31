"""一键成曲纯逻辑：段落表 / 主旋律 / 平衡 / 自带乐谱 / 编排（不渲染、不联网）。"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path

import numpy as np
import pytest

from tsov.arrange.library import available_packs, load_patterns
from tsov.core.key import key_pitch_classes
from tsov.core.score import Instrument, Score, Track
from tsov.host import EditBatch
from tsov.simple import balance, compose as compose_mod
from tsov.simple.melody import write_song
from tsov.simple.plan import DURATIONS, MOODS, STYLES, build_plan, plan_for_score
from tsov.simple.source import MelodySource, load_melody

from unit._cleanup import rmtree_force

SR = 8000


class FakeRenderer:
    """每轨给一段响度与推子成正比的正弦；mix = 求和。"""

    samplerate = SR

    def __init__(self, score):
        self.score = score

    def track(self, i):
        t = self.score.tracks[i]
        amp = 0.05 * (i + 1) * t.instrument.volume if t.notes else 0.0
        wave = amp * np.sin(2 * np.pi * 220 * np.arange(SR * 4) / SR)
        return np.stack([wave, wave], axis=1)

    def mix(self):
        return sum(self.track(i) for i in range(len(self.score.tracks)))

    def close(self):
        pass


def empty_score():
    return Score(title="t", tracks=[Track(name="melody", instrument=Instrument(), notes=[])])


@pytest.fixture()
def root():
    d = Path("output") / f"simple-{uuid.uuid4().hex[:10]}"
    d.mkdir(parents=True)
    try:
        yield d
    finally:
        rmtree_force(d)


def run(root, score=None, **kw):
    opts = {"name": "p", "style": "piano-ballad-duet", "mood": "gentle", "duration_sec": 60, "seed": 1,
            "open_renderer": FakeRenderer, "llm_key": "", **kw}
    return compose_mod.compose(root, score or empty_score(), **opts)


def play(score, commands):
    eb = EditBatch(label="t")
    for c in commands:
        eb.add(c["op"], track=int(c.get("track", 0)), index=c.get("index"), value=c.get("value"))
    out, res = eb.apply(score)
    assert res.errors == []
    return out


def test_every_style_card_has_a_matching_pattern_library():
    assert {s.id for s in STYLES} == set(available_packs())
    for s in STYLES:
        assert load_patterns(s.id).meter == s.meter


@pytest.mark.parametrize("style", [s.id for s in STYLES])
def test_plan_hits_duration_and_ends_on_whole_phrases(style):
    for mood in MOODS:
        for d in DURATIONS:
            p = build_plan(style, mood=mood["id"], duration_sec=d["sec"], seed=1)
            assert abs(p.duration_sec - d["sec"]) <= d["sec"] * 0.07
            assert p.style.bpm[0] <= p.tempo <= p.style.bpm[1]
            assert all(s.bars % p.phrase_bars == 0 for s in p.sections)
            assert any(s.kind == "chorus" for s in p.sections)
            ends = [s.start_bar + s.bars for s in p.sections]
            assert [s.start_bar for s in p.sections] == [0, *ends[:-1]]


def test_moods_change_the_speed():
    t = [build_plan("rock-band", mood=m["id"], duration_sec=180, seed=1).tempo for m in MOODS]
    assert t[0] < t[1] < t[2]


@pytest.mark.parametrize("style", [s.id for s in STYLES])
def test_melody_stays_in_key_in_range_and_in_order(style):
    for seed in range(12):
        p = build_plan(style, mood="standard", duration_sec=60, seed=seed)
        g = write_song(p)
        scale = key_pitch_classes(g.key)
        lo, hi = p.style.register
        assert all(n["pitch_midi"] % 12 in scale and lo <= n["pitch_midi"] <= hi for n in g.notes)
        assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(g.notes, g.notes[1:]))   # 单声部，不重叠
        assert g.notes[-1]["end"] <= p.duration_sec + 1e-6
        assert [c["bar"] for c in g.chords] == list(range(1, p.bars + 1))
        for n in g.notes:                                    # 每小节重拍上的音属于当小节和弦
            bar = n["start"] / p.bar_sec
            if abs(bar - round(bar)) < 1e-4:
                assert n["pitch_midi"] % 12 in g.chords[round(bar)]["tones"]


def test_same_seed_same_song_other_seed_other_song():
    p1, p2 = (build_plan("pop-band-standard", mood="standard", duration_sec=60, seed=s) for s in (1, 2))
    assert write_song(p1) == write_song(p1)
    assert write_song(p1).notes != write_song(p2).notes


def test_balance_puts_melody_above_backing_and_limits_the_bus():
    assert balance.target_db("piano", {"gm_program": 0, "level_hint_db": -3}) < balance.target_db(None, None)
    assert balance.target_db("e_drums", {"gm_program": None, "level_hint_db": 0}) == 0
    assert balance.fader_values([-20.0, -10.0, None], [-1.0, -7.0, -7.0], [1.0, 1.0, 0.8])[2] == 0.8
    # 目标差 6 dB、实测已差 -10 dB → 第二轨要比第一轨低 16 dB
    a, b, _ = balance.fader_values([-20.0, -10.0, None], [-1.0, -7.0, -7.0], [1.0, 1.0, 0.8])
    assert 20 * np.log10(b / a) == pytest.approx(-16, abs=0.05)
    assert balance.master_gain_db(-30.0, 0.9) == pytest.approx(2.9, abs=0.1)     # 峰值空间先用完
    assert balance.master_gain_db(-60.0, 0.001) == balance.MASTER_GAIN_DB[1]
    assert balance.active_loudness(np.zeros((SR, 2)), SR) is None


def test_compose_writes_whole_song(root):
    score = empty_score()
    before = copy.deepcopy(score)
    steps = []
    c = run(root, score, progress=steps.append)
    assert score == before                                  # 不动传进来的谱
    assert steps == ["structure", "melody", "arrange", "balance"]
    out = play(score, c.commands)
    assert [t.name for t in out.tracks] == ["主旋律", "钢琴", "弦乐铺底"]
    assert all(t.notes for t in out.tracks)
    assert [e.type for e in out.master.effects] == ["gain", "brickwall"]
    assert [b.label for b in out.bookmarks] == [s.label for s in c.plan.sections]
    assert c.ai_used is False and any("AI" in n for n in c.notes)
    end = c.plan.duration_sec
    assert max(n.end for t in out.tracks for n in t.notes) <= end + 1e-3


def test_backing_uses_the_chords_the_melody_was_written_on(root):
    c = run(root, style="pop-band-standard")
    song = write_song(c.plan)
    out = play(empty_score(), c.commands)
    bass = next(t for t in out.tracks if t.name == "贝斯")
    for n in bass.notes:
        chord = song.chords[int(n.start / c.plan.bar_sec + 1e-4)]
        assert n.pitch_midi % 12 in chord["tones"]


def test_compose_twice_replaces_instead_of_piling_up(root):
    out = play(empty_score(), run(root).commands)
    again = play(out, run(root, out, style="rock-band").commands)
    assert again.tracks[0].name == "主旋律" and "钢琴" not in [t.name for t in again.tracks]
    assert len(again.master.effects) == 2


def test_fills_land_before_choruses(root):
    c = run(root, style="rock-band", duration_sec=120)
    batch = json.loads((root / "arrange" / f"{c.batch_ts}.json").read_text(encoding="utf-8"))
    secs = batch["facts"]["sections"]
    drums = batch["plan"]["roles"]["e_drums"]
    for cur, nxt in zip(secs, secs[1:]):
        assert bool(drums[str(cur["index"])]["fill"]) == (nxt["kind"] == "chorus")


def test_failed_arrange_and_balance_are_reported_not_hidden(root, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("坏了")

    monkeypatch.setattr(compose_mod, "generate_batch", boom)
    c = run(root, open_renderer=boom)
    assert [t.name for t in play(empty_score(), c.commands).tracks] == ["主旋律"]
    assert any("伴奏没有做成" in n and "坏了" in n for n in c.notes)
    assert any("音量没有自动调好" in n for n in c.notes)


def _midi(path, tracks, tempo=100.0, sig=(4, 4)):
    import pretty_midi

    pm = pretty_midi.PrettyMIDI(initial_tempo=tempo)
    pm.time_signature_changes.append(pretty_midi.TimeSignature(*sig, 0))
    for name, drum, notes in tracks:
        ins = pretty_midi.Instrument(program=0, is_drum=drum, name=name)
        ins.notes = [pretty_midi.Note(90, p, s, e) for p, s, e in notes]
        pm.instruments.append(ins)
    pm.write(str(path))


def test_own_score_picks_the_melody_and_keeps_tempo(root):
    bar = 2.4
    mel = [(72 + i % 5, 2 * bar + i * 0.6, 2 * bar + i * 0.6 + 0.5) for i in range(40)]
    chords = [(p, i * bar, i * bar + 2.3) for i in range(12) for p in (48, 52, 55)]
    f = root / "a.mid"
    _midi(f, [("chords", False, chords), ("top", False, mel), ("kit", True, [(36, 0, 0.1)] * 90)])
    src = load_melody(f)
    assert src.track_name == "top" and src.skipped_tracks == 2
    assert src.tempo == pytest.approx(100) and src.meter == "4/4"
    assert src.notes[0]["start"] == pytest.approx(0, abs=0.01)    # 开头两小节空白裁掉
    assert src.bars == 10
    c = run(root, style="pop-band-standard", source=src)
    out = play(empty_score(), c.commands)
    assert out.tempo == src.tempo and len(out.tracks[0].notes) == 40
    assert c.plan.bars == 10 and any("top" in n for n in c.notes)


def test_own_score_errors_are_plain_chinese(root):
    bad = root / "x.mid"
    bad.write_bytes(b"not midi")
    with pytest.raises(ValueError, match="读不出来"):
        load_melody(bad)
    drums = root / "d.mid"
    _midi(drums, [("kit", True, [(36, 0, 0.2), (38, 0.5, 0.7)])])
    with pytest.raises(ValueError, match="只有鼓"):
        load_melody(drums)
    with pytest.raises(ValueError, match="高速术力口"):
        plan_for_score("rock-band", mood="standard", seed=1, tempo=100, meter="6/8", bars=16)
    with pytest.raises(ValueError, match="4/4 和 6/8"):
        plan_for_score("rock-band", mood="standard", seed=1, tempo=100, meter="3/4", bars=16)


def test_short_or_odd_length_scores_still_get_sections():
    for bars in (1, 3, 5, 17, 43):
        p = plan_for_score("rock-band", mood="standard", seed=1, tempo=100, meter="4/4", bars=bars)
        assert p.bars == bars
    assert isinstance(MelodySource("a", 0, 100, "4/4", 1, []), MelodySource)


# ── 限时版 AI 选型 ──────────────────────────────────────────────


def _quick_facts():
    from tsov.arrange.library import load_patterns
    lib = load_patterns("pop-band-standard")
    facts = {"pack": "pop-band-standard", "roles": lib.catalog(), "fills": lib.fill_catalog(),
             "sections": [{"index": 0, "label": "主歌", "kind": "verse"},
                          {"index": 1, "label": "副歌", "kind": "chorus"}]}
    return lib, facts


def test_quick_decide_uses_valid_ids_and_keeps_default_for_the_rest():
    import json

    from tsov.arrange.decide import decide_quick, default_plan
    lib, facts = _quick_facts()
    good, short, wrong = lib.role_ids()[:3]
    vid = sorted(lib.role(good)["variants"])[-1]
    seen = []

    def post(p):
        seen.append(p)
        return json.dumps({"roles": {good: [vid, vid], short: ["x"], wrong: ["不存在", "不存在"], "外星人": ["a", "b"]}})

    out = decide_quick(facts, timeout=1, key="k", post=post, library=lib)
    base = default_plan(lib, facts)
    assert [out["roles"][good][s]["variant"] for s in ("0", "1")] == [vid, vid]
    assert out["roles"][short] == base["roles"][short] and out["roles"][wrong] == base["roles"][wrong]
    assert "外星人" not in out["roles"]
    assert out["stats"]["source"] == "mixed" and len(seen) == 1 and "fills" not in seen[0]


@pytest.mark.parametrize("answer,word", [(TimeoutError("timed out"), "秒内没有答完"), ("你好", "没有给出可用的回答"),
                                         ('{"roles": {}}', "没有一条可用")])
def test_quick_decide_falls_back_once_and_says_why(answer, word):
    from tsov.arrange.decide import decide_quick, default_plan
    lib, facts = _quick_facts()
    calls = []

    def post(p):
        calls.append(1)
        if isinstance(answer, Exception):
            raise answer
        return answer

    out = decide_quick(facts, timeout=35, key="k", post=post, library=lib)
    assert out["roles"] == default_plan(lib, facts)["roles"]
    assert out["stats"]["source"] == "default" and word in out["stats"]["errors"][0] and len(calls) == 1
