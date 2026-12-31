"""主旋律生成（纯函数；同一计划 + 同一种子 = 同一首）。

先定和弦进行，再在和弦上写旋律：重拍落和弦音，弱拍走音阶。和弦同时交给配器，
所以伴奏与主旋律一定同调同和弦（不靠事后猜和弦）。

记忆点靠重复：每种段型只写一对乐句（问句 / 答句），同段型再次出现时原样重复。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from ..core.names import NOTE_NAMES
from ..core.key import KEY_SCALES
from .plan import SongPlan

# 每句 4 个和弦（级数 0 起）。大调 0=I；小调 0=i（自然小调）。避开减三和弦。
_PROG = {
    "major": {
        "verse": ((0, 4, 5, 3), (0, 5, 3, 4), (5, 3, 0, 4)),
        "pre": ((3, 4, 5, 4), (1, 4, 2, 4)),
        "chorus": ((3, 4, 2, 5), (0, 4, 5, 3), (5, 3, 0, 4)),
        "bridge": ((5, 2, 3, 4), (3, 0, 1, 4)),
        "outro": ((3, 4, 0, 0),),
    },
    "minor": {
        "verse": ((0, 5, 2, 6), (0, 3, 5, 6), (0, 6, 5, 6)),
        "pre": ((3, 6, 2, 5), (5, 6, 3, 4)),
        "chorus": ((5, 6, 0, 0), (0, 5, 2, 6), (5, 2, 6, 0)),
        "bridge": ((3, 0, 5, 6), (5, 2, 3, 4)),
        "outro": ((5, 6, 0, 0),),
    },
}

# 节奏型：一个和弦内的（起点, 时值），单位 = 八分音符。4/4 一个和弦 8 格；6/8 一个和弦两小节 = 12 格。
_RHYTHM = {
    8: {
        "calm": (((0, 3), (3, 1), (4, 4)), ((0, 2), (2, 2), (4, 3)), ((1, 1), (2, 2), (4, 2), (6, 2))),
        "move": (((0, 2), (2, 1), (3, 1), (4, 2), (6, 2)), ((0, 1), (1, 1), (2, 2), (4, 2), (6, 1), (7, 1)),
                 ((0, 3), (3, 3), (6, 2))),
        "end": (((0, 2), (2, 5)), ((0, 6),)),
    },
    12: {
        "calm": (((0, 6), (6, 6)), ((0, 4), (4, 2), (6, 6)), ((0, 3), (3, 3), (6, 5))),
        "move": (((0, 2), (2, 1), (3, 3), (6, 2), (8, 1), (9, 3)), ((0, 3), (3, 2), (5, 1), (6, 3), (9, 3)),
                 ((0, 1), (1, 1), (2, 1), (3, 3), (6, 3), (9, 3))),
        "end": (((0, 3), (3, 8)), ((0, 9),)),
    },
}
_FEEL = {"verse": "calm", "pre": "move", "chorus": "move", "bridge": "calm"}
_CENTER = {"verse": 0.30, "pre": 0.42, "chorus": 0.62, "bridge": 0.48}   # 音区重心（占音域的比例）
_VEL = {"intro": 0.58, "verse": 0.68, "pre": 0.74, "chorus": 0.84, "interlude": 0.72, "bridge": 0.7, "outro": 0.6}
_MOOD_VEL = {"gentle": 0.9, "standard": 1.0, "energetic": 1.08}


def mood_velocity(mood: str) -> float:
    """情绪 → 主旋律整体力度的倍数。"""
    return _MOOD_VEL[mood]


@dataclass
class Song:
    key: str
    notes: list[dict]            # set_notes 形状
    chords: list[dict]           # facts["chords"]["per_bar"] 形状（每小节一条）


def _triad(tonic: int, mode: str, degree: int) -> dict:
    scale = sorted(KEY_SCALES[mode])
    pcs = [(tonic + scale[(degree + k) % 7]) % 12 for k in (0, 2, 4)]
    kind = "minor" if (pcs[1] - pcs[0]) % 12 == 3 else "major"
    return {"root_pc": pcs[0], "kind": kind, "tones": sorted(pcs),
            "label": f"{NOTE_NAMES[pcs[0]]}{'m' if kind == 'minor' else ''}"}


def _nearest(pcs, target: float, lo: int, hi: int, avoid: int | None = None) -> int:
    cands = [p for p in range(lo, hi + 1) if p % 12 in pcs]
    if avoid is not None and len(cands) > 1:
        cands = [p for p in cands if p != avoid]
    return min(cands, key=lambda p: (abs(p - target), p))


def _phrase(rng: random.Random, kind: str, degrees, *, tonic: int, mode: str, span: int,
            lo: int, hi: int, answer_to: list | None) -> list[tuple[int, int, int, int]]:
    """一句 = 4 个和弦 → [(和弦序, 起点格, 时值格, 音高)]。答句沿用问句前半，后半换收束。"""
    scale = {(tonic + s) % 12 for s in KEY_SCALES[mode]}
    center = lo + (hi - lo) * _CENTER[kind]
    cells = _RHYTHM[span][_FEEL[kind]]
    strong = 6 if span == 12 else 0                        # 6/8 一个和弦两小节，第二小节的头也是重拍
    motif = rng.choice(cells)
    order = [motif, motif, rng.choice(cells), rng.choice(_RHYTHM[span]["end"])]   # A A B 收
    contour = [rng.uniform(-1.0, 3.0), rng.uniform(1.0, 5.0), rng.uniform(2.0, 6.0), rng.uniform(-3.0, 0.0)]
    out = [x for x in (answer_to or []) if x[0] < 2]
    prev = out[-1][3] if out else None
    repeats = 0
    for ci in range(2 if answer_to else 0, 4):
        tones = set(_triad(tonic, mode, degrees[ci])["tones"])
        for k, (at, ln) in enumerate(order[ci]):
            aim = center + contour[ci]
            if prev is None:
                pitch = _nearest(tones, aim, lo, hi)
            elif k == 0 or ln >= 3 or at == strong:        # 重拍 / 长音 / 每个和弦的头一个音：和弦音，不大跳
                pitch = _nearest(tones, max(prev - 5, min(prev + 5, aim)), lo, hi)
            else:                                          # 弱拍短音：音阶级进
                step = 2 if (aim > prev or (abs(aim - prev) < 2 and rng.random() < 0.5)) else -2
                pitch = _nearest(scale, prev + step, lo, hi, avoid=prev)
            repeats = repeats + 1 if pitch == prev else 0
            if repeats >= 2:
                pitch = _nearest(tones, pitch, lo, hi, avoid=pitch)
                repeats = 0
            out.append((ci, at, ln, pitch))
            prev = pitch
    if answer_to:                                          # 答句落在最后一个和弦的根音上：听着「说完了」
        ci, at, ln, pitch = out[-1]
        out[-1] = (ci, at, ln, _nearest({_triad(tonic, mode, degrees[3])["root_pc"]}, pitch, lo, hi))
    return out


def _sparse(phrase: list) -> list:
    """前奏 / 尾奏用：每个和弦只留第一个音并拉长（主题的影子）。"""
    seen, out = set(), []
    for ci, at, ln, pitch in phrase:
        if ci not in seen:
            seen.add(ci)
            out.append((ci, 0, 0, pitch))                  # 时值 0 = 占满整个和弦
    return out


def write_song(plan: SongPlan) -> Song:
    """段落表 → 和弦 + 主旋律。"""
    rng = random.Random(f"{plan.style.id}|{plan.mood}|{plan.seed}")
    mode = rng.choice(plan.style.modes)
    tonic = rng.choice((0, 2, 4, 5, 7, 9, 10))
    lo, hi = plan.style.register
    span_bars = plan.phrase_bars // 4                      # 一个和弦占几小节
    slot = plan.bar_sec * span_bars
    span = 12 if plan.meter == "6/8" else 8
    grid = slot / span

    degrees = {k: rng.choice(v) for k, v in _PROG[mode].items()}
    lines: dict[str, tuple[list, list]] = {}
    for kind in ("verse", "pre", "chorus", "bridge"):
        ask = _phrase(rng, kind, degrees[kind], tonic=tonic, mode=mode, span=span, lo=lo, hi=hi, answer_to=None)
        ans = _phrase(rng, kind, degrees[kind], tonic=tonic, mode=mode, span=span, lo=lo, hi=hi, answer_to=ask)
        lines[kind] = (ask, ans)
    degrees["intro"], degrees["interlude"] = degrees["verse"], degrees["chorus"]
    mv = _MOOD_VEL[plan.mood]

    notes: list[dict] = []
    chords: list[dict] = []
    for sec in plan.sections:
        kind = sec.kind
        n_phrases = sec.bars // plan.phrase_bars
        for pi in range(n_phrases):
            t0 = (sec.start_bar + pi * plan.phrase_bars) * plan.bar_sec
            for ci in range(4):
                for _ in range(span_bars):
                    chords.append({"bar": len(chords) + 1, **_triad(tonic, mode, degrees[kind][ci])})
            if kind == "intro":
                line = _sparse(lines["verse"][0])
            elif kind == "outro":
                line = [(ci, 0, 0, _nearest(set(_triad(tonic, mode, degrees[kind][ci])["tones"]),
                                            lo + (hi - lo) * 0.35, lo, hi)) for ci in range(3)]
                line[2] = (2, 0, -1, _nearest({tonic}, line[2][3], lo, hi))     # 主音一直拉到句末
            elif kind == "interlude":
                line = lines["chorus"][pi % 2]
            else:
                line = lines[kind][pi % 2]
            for ci, at, ln, pitch in line:
                start = t0 + ci * slot + at * grid
                dur = slot if ln == 0 else (2 * slot if ln < 0 else ln * grid)
                accent = 0.05 if at == 0 else (0.0 if at % (span // 2) == 0 else -0.05)
                vel = min(1.0, (_VEL[kind] + accent + rng.uniform(-0.02, 0.02)) * mv)
                notes.append({"start": round(start, 6), "end": round(start + dur * 0.96, 6),
                              "pitch_midi": int(pitch), "velocity": round(vel, 3)})
    return Song(key=f"{NOTE_NAMES[tonic]} {mode}", notes=notes, chords=chords)
