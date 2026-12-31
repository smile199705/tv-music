"""用户自带乐谱（MIDI）→ 主旋律：挑一条轨、裁掉开头整小节空白。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from importlib import import_module

from ..core.score import parse_time_signature
from .plan import bar_seconds

MAX_SEC = 600.0
_NAMES = ("melody", "vocal", "voice", "lead", "主旋律", "旋律", "人声", "主唱")


@dataclass
class MelodySource:
    track_name: str
    skipped_tracks: int
    tempo: float
    meter: str
    bars: int
    notes: list[dict]


def _mono_ratio(notes) -> float:
    """不与前一个音明显重叠的比例（越高越像单声部旋律）。"""
    ns = sorted(notes, key=lambda n: (n.start, -n.pitch_midi))
    clear = sum(1 for a, b in zip(ns, ns[1:]) if b.start >= a.start + 0.6 * (a.end - a.start))
    return clear / max(1, len(ns) - 1)


def pick_melody(tracks):
    """名字像旋律的优先；否则在音符够多的轨里挑「单声部、音区高」的。鼓不参与。"""
    pool = [t for t in tracks if t.notes and t.instrument.program != "drums"]
    if not pool:
        raise ValueError("这份乐谱里没有能当主旋律的音轨（可能只有鼓）")
    named = [t for t in pool if any(k in t.name.lower() for k in _NAMES)]
    pool = named or pool
    most = max(len(t.notes) for t in pool)
    pool = [t for t in pool if len(t.notes) >= most * 0.2]
    return max(pool, key=lambda t: _mono_ratio(t.notes) * 24
               + sum(n.pitch_midi for n in t.notes) / len(t.notes) * 0.5)


def load_melody(path) -> MelodySource:
    """读 MIDI → 主旋律（读不出 / 拍号速度不支持 → ValueError，文案直接给用户看）。"""
    try:
        parsed = import_module("tsov.midi.import").midi_to_score(path)
    except Exception as e:  # noqa: BLE001 —— 第三方解析器的异常种类不可枚举
        raise ValueError("这个文件读不出来，请确认是 .mid 乐谱文件") from e
    tracks = [t for t in parsed.tracks if t.notes]
    if not tracks:
        raise ValueError("这份乐谱是空的，没有任何音符")
    t = pick_melody(tracks)
    tempo = round(float(parsed.tempo), 3)
    num, den = parse_time_signature(parsed.time_signature)
    meter = f"{num}/{den}"
    if not 20.0 <= tempo <= 400.0:
        raise ValueError(f"乐谱的速度不正常（{tempo:g}），处理不了")
    bar = bar_seconds(tempo, meter)
    shift = math.floor(min(n.start for n in t.notes) / bar + 1e-4) * bar
    end = max(n.end for n in t.notes) - shift
    if end > MAX_SEC:
        raise ValueError("乐谱超过 10 分钟，太长了")
    notes = [{"start": round(max(0.0, n.start - shift), 6), "end": round(n.end - shift, 6),
              "pitch_midi": int(n.pitch_midi), "velocity": round(float(n.velocity), 3)}
             for n in t.notes if n.end - n.start > 1e-4]
    return MelodySource(t.name.strip() or "第一条音轨", len(tracks) - 1, tempo, meter,
                        max(1, math.ceil(end / bar - 1e-4)), notes)
