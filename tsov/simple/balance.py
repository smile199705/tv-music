"""音量平衡（确定性）：实测各轨响度 → 推子值，让主旋律突出且整体不削波。

目标取风格包每个角色的 level_hint_db（鼓 = 0 dB），主旋律固定在伴奏之上。
不复用 tune 的目标绑定：它按轨名认角色，会把「主旋律」当成点缀用的合成器主音，压得过低。
"""

from __future__ import annotations

import math

import numpy as np

MELODY_DB = -1.0          # 主旋律（相对鼓 0 dB）
BACKING_MAX_DB = -7.0     # 和声 / 点缀类伴奏的上限（鼓与贝斯不受此限）
PEAK_DBFS = -1.0          # 整混峰值上限（总线限制器的天花板）
LOUDNESS_DB = -17.0       # 整混响度（有声部分）的大致目标
MASTER_GAIN_DB = (-12.0, 18.0)  # 总线增益范围（竖琴这类轻音色当主旋律时要补得多；峰值另有上限）
LIMIT_DB = 3.0            # 最多让限制器压掉这么多峰值，再多会发闷
_WIN_SEC = 0.4


class StemRenderer:
    """单轨 / 整混渲染（立体声；走工程 stem 缓存，后面渲试听时直接命中）。"""

    def __init__(self, engine, root, score):
        from ..host.cache import StemStore

        self.samplerate = int(engine.samplerate)
        self._cache = StemStore(root)
        self._session = engine.load(score, base_dir=root)

    def _render(self, **kw):
        from ..host.mix import render_buses

        return render_buses(self._session, self.samplerate, stereo=True, auto_scale=False,
                            cache=self._cache, **kw)

    def track(self, i: int):
        return self._render(only_track=int(i), include_bus_processing=False, include_master_processing=False)

    def mix(self):
        return self._render()

    def close(self) -> None:
        self._session.close()


def active_loudness(audio, samplerate: int) -> float | None:
    """有声部分的响度（dB）：只统计离最响窗 20 dB 以内的窗，免得「只在副歌出现」的轨被误判偏轻。"""
    a = np.asarray(audio, dtype=np.float64)
    if a.ndim == 1:
        a = a[:, None]
    w = max(1, int(_WIN_SEC * samplerate))
    n = a.shape[0] // w
    if n == 0:
        return None
    power = (a[: n * w] ** 2).mean(axis=1).reshape(n, w).mean(axis=1)
    top = float(power.max())
    if top <= 1e-12:
        return None
    return 10.0 * math.log10(float(power[power >= top * 0.01].mean()))


def target_db(role: str | None, spec: dict | None) -> float:
    """角色 → 目标响度（role=None = 主旋律）。"""
    if role is None:
        return MELODY_DB
    hint = float((spec or {}).get("level_hint_db") or 0.0)
    if (spec or {}).get("gm_program") is None or "bass" in role:
        return hint
    return min(hint, BACKING_MAX_DB)


def fader_values(loudness: list[float | None], targets: list[float], volumes: list[float]) -> list[float]:
    """实测 + 目标 → 推子（最大的一轨归到 1.0；无声轨不动）。"""
    raw = [None if db is None or v <= 0 else v * 10.0 ** ((t - db) / 20.0)
           for db, t, v in zip(loudness, targets, volumes)]
    top = max((x for x in raw if x is not None), default=1.0)
    return [v if x is None else round(max(0.02, x / top), 4) for x, v in zip(raw, volumes)]


def master_gain_db(loudness: float | None, peak: float) -> float:
    """整混增益（dB）：往响度目标靠，峰值最多超出上限 LIMIT_DB（交给限制器）。"""
    if loudness is None or peak <= 1e-9:
        return 0.0
    room_peak = PEAK_DBFS + LIMIT_DB - 20.0 * math.log10(peak)
    lo, hi = MASTER_GAIN_DB
    return round(max(lo, min(hi, room_peak, LOUDNESS_DB - loudness)), 1)


def balance_commands(score, targets: list[float], open_renderer) -> list[dict]:
    """score 各轨 → 每轨推子 + 总线「增益 → 砖墙限制器」。

    限制器必须有：实时宿主（播放 / 导出）比离线试听最多响 5 dB，只按离线峰值算会在导出里削波。
    总线效果在总推子之前，所以增益用效果而不是推子。
    """
    from copy import deepcopy

    volumes = [float(t.instrument.volume) for t in score.tracks]
    r = open_renderer(score)
    try:
        loud = [active_loudness(r.track(i), r.samplerate) for i in range(len(score.tracks))]
    finally:
        r.close()
    volumes = fader_values(loud, targets, volumes)
    trial = deepcopy(score)
    for t, v in zip(trial.tracks, volumes):
        t.instrument.volume = v
    r = open_renderer(trial)
    try:
        mix = np.asarray(r.mix())
        peak = float(np.max(np.abs(mix))) if mix.size else 0.0
        mix_loud = active_loudness(mix, r.samplerate)
    finally:
        r.close()
    cmds = [{"op": "set_track_mix", "track": i, "value": {"volume": v}} for i, v in enumerate(volumes)]
    cmds.append({"op": "add_effect", "value": {"target": "master", "type": "gain",
                                               "params": {"gain_db": master_gain_db(mix_loud, peak)}}})
    cmds.append({"op": "add_effect", "value": {"target": "master", "type": "brickwall",
                                               "params": {"ceiling_db": PEAK_DBFS, "release_ms": 100.0}}})
    return cmds
