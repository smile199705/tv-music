"""选项 → 段落表与速度（纯函数，确定性）。

- 乐句：4/4 一句 4 小节；6/8 风格速度很快（一小节约 0.6 秒），一句 8 小节。每段是整数句。
- 速度：谱面 tempo 一律是四分音符口径。6/8 风格卡的 BPM 按附点四分音符计，换算 ×1.5。
- 段名必须能被 tsov/arrange/facts.py 的段型表识别（配器按段型选织体）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.score import parse_time_signature

SECTION_LABELS = {"intro": "前奏", "verse": "主歌", "pre": "预副歌", "chorus": "副歌",
                  "interlude": "间奏", "bridge": "桥段", "outro": "尾奏"}


@dataclass(frozen=True)
class Style:
    """一张曲风卡（id = 风格包名）。"""

    id: str
    label: str
    hint: str
    program: str                     # 主旋律音色（GM 名）
    register: tuple[int, int]        # 主旋律音域（MIDI）
    meter: str
    bpm: tuple[float, float]         # 谱面 tempo（四分音符口径）
    modes: tuple[str, ...]           # 可用调式（按种子挑）


STYLES: tuple[Style, ...] = (
    Style("piano-ballad-duet", "抒情钢琴", "慢歌，小提琴唱主旋律，钢琴伴奏", "violin", (60, 84), "4/4", (58, 80),
          ("major", "minor")),
    Style("pop-band-standard", "流行乐队", "鼓、贝斯、吉他、钢琴，像电台里的歌", "piano", (60, 84), "4/4", (100, 132),
          ("major",)),
    Style("rock-band", "摇滚", "失真吉他加重鼓，有冲劲", "guitar_overdrive", (57, 81), "4/4", (110, 160),
          ("minor", "major")),
    Style("edm-electro-4-4", "电子舞曲", "四拍重鼓点，适合运动、混剪", "synth_lead", (60, 84), "4/4", (122, 132),
          ("minor",)),
    Style("orchestral-basic", "管弦乐", "弦乐、铜管、定音鼓，像影视配乐", "violin", (62, 86), "4/4", (60, 120),
          ("minor", "major")),
    Style("wotaiko-fast-6-8", "高速术力口", "很快的二次元电子风", "piano", (62, 86), "6/8", (285, 315),
          ("minor",)),
)

MOODS = (
    {"id": "gentle", "label": "温柔", "hint": "慢一点，收着演"},
    {"id": "standard", "label": "标准", "hint": "不快不慢"},
    {"id": "energetic", "label": "激烈", "hint": "快一点，更有劲"},
)
DURATIONS = ({"sec": 60, "label": "1 分钟"}, {"sec": 120, "label": "2 分钟"}, {"sec": 180, "label": "3 分钟"})

_STRENGTH = {"gentle": "soft", "standard": "standard", "energetic": "full"}
_TEMPO_POS = {"gentle": 0.2, "standard": 0.5, "energetic": 0.85}   # 在曲风速度区间里的位置

# 段落顺序（短 → 长）：取「每段至少一句仍放得下」的最长一档
_FORMS: tuple[tuple[str, ...], ...] = (
    ("chorus",),
    ("verse", "chorus"),
    ("verse", "chorus", "outro"),
    ("intro", "verse", "chorus", "outro"),
    ("intro", "verse", "pre", "chorus", "outro"),
    ("intro", "verse", "chorus", "verse", "chorus", "outro"),
    ("intro", "verse", "pre", "chorus", "verse", "chorus", "outro"),
    ("intro", "verse", "pre", "chorus", "interlude", "verse", "pre", "chorus", "outro"),
    ("intro", "verse", "pre", "chorus", "interlude", "verse", "pre", "chorus", "bridge", "chorus", "outro"),
)
_WEIGHT = {"intro": 1.0, "verse": 2.0, "pre": 1.0, "chorus": 2.2, "interlude": 1.0, "bridge": 1.0, "outro": 1.0}


@dataclass(frozen=True)
class Section:
    kind: str
    start_bar: int        # 0 起
    bars: int

    @property
    def label(self) -> str:
        return SECTION_LABELS[self.kind]


@dataclass
class SongPlan:
    style: Style
    mood: str
    strength: str
    seed: int
    meter: str
    tempo: float
    bar_sec: float
    phrase_bars: int
    sections: list[Section] = field(default_factory=list)

    @property
    def bars(self) -> int:
        return sum(s.bars for s in self.sections)

    @property
    def duration_sec(self) -> float:
        return round(self.bars * self.bar_sec, 3)


def get_style(style_id: str) -> Style:
    for s in STYLES:
        if s.id == str(style_id):
            return s
    raise ValueError(f"没有这种曲风：{style_id!r}")


def bar_seconds(tempo: float, meter: str) -> float:
    """一小节秒数（与 arrange.facts 同式：60/bpm × 4·num/den）。"""
    num, den = parse_time_signature(meter)
    return 60.0 / float(tempo) * (4.0 * num / den)


def phrase_bars(meter: str) -> int:
    return 8 if meter == "6/8" else 4


def _sections(units: int, per_unit: int, extra_bars: int = 0) -> list[Section]:
    """句数 → 段落表；extra_bars 是凑不满一句的零头，并进最后一段。"""
    units = max(1, int(units))
    form = max((f for f in _FORMS if len(f) <= units), key=len)
    got = [1] * len(form)
    for _ in range(units - len(form)):
        # 给「相对该有的长度最短」的段加一句；并列时先给后面的副歌
        i = min(range(len(form)), key=lambda k: (got[k] / _WEIGHT[form[k]], form[k] != "chorus", -k))
        got[i] += 1
    out, bar = [], 0
    for i, (kind, n) in enumerate(zip(form, got)):
        bars = n * per_unit + (extra_bars if i == len(form) - 1 else 0)
        out.append(Section(kind, bar, bars))
        bar += bars
    return out


def _mood(mood: str) -> str:
    if mood not in _STRENGTH:
        raise ValueError(f"没有这种情绪：{mood!r}")
    return mood


def build_plan(style_id: str, *, mood: str, duration_sec: int, seed: int) -> SongPlan:
    """从零写歌：先按情绪定速度，再定句数，最后微调速度贴近目标时长（不出曲风速度区间）。"""
    style = get_style(style_id)
    mood = _mood(mood)
    if int(duration_sec) not in {d["sec"] for d in DURATIONS}:
        raise ValueError(f"时长只能是 1、2、3 分钟：{duration_sec!r}")
    lo, hi = style.bpm
    tempo = lo + (hi - lo) * _TEMPO_POS[mood]
    per = phrase_bars(style.meter)
    units = max(4, round(duration_sec / (bar_seconds(tempo, style.meter) * per)))
    exact = tempo * (units * per * bar_seconds(tempo, style.meter)) / duration_sec
    tempo = float(round(min(hi, max(lo, exact, tempo * 0.94), tempo * 1.06)))
    return SongPlan(style, mood, _STRENGTH[mood], int(seed), style.meter, tempo,
                    bar_seconds(tempo, style.meter), per, _sections(units, per))


def mood_tempo(style_id: str, mood: str) -> float:
    """整首换情绪时的目标速度（曲风速度区间里该情绪的位置）。"""
    style = get_style(style_id)
    _mood(mood)
    lo, hi = style.bpm
    return float(round(lo + (hi - lo) * _TEMPO_POS[mood]))


def mood_strength(mood: str) -> str:
    return _STRENGTH[_mood(mood)]


def plan_for_score(style_id: str, *, mood: str, seed: int, tempo: float, meter: str, bars: int) -> SongPlan:
    """已有乐谱：速度、拍号、长度都跟谱走，只按句数自动划分段落。"""
    style = get_style(style_id)
    mood = _mood(mood)
    if meter != style.meter:
        fits = "、".join(s.label for s in STYLES if s.meter == meter)
        tip = f"可以换成：{fits}" if fits else "目前只支持 4/4 和 6/8 拍的乐谱"
        raise ValueError(f"这份乐谱是 {meter} 拍，「{style.label}」是 {style.meter} 拍，配不上。{tip}")
    per = phrase_bars(meter)
    bars = max(1, int(bars))
    secs = _sections(bars // per, per, bars % per) if bars >= per else [Section("chorus", 0, bars)]
    return SongPlan(style, mood, _STRENGTH[mood], int(seed), meter, float(tempo),
                    bar_seconds(tempo, meter), per, secs)
