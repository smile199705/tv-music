"""「再说一句」：在当前谱面上只改说到的那一处（不改工程，只产出命令）。

没说到的段落和乐器，音符原样保留。多条动作依次在副本上试算，合成一串命令，一步撤销。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from ..arrange.expand import expand_role_section, role_track_name
from ..arrange.facts import build_arrange_facts
from ..arrange.library import load_patterns
from .balance import active_loudness
from .compose import apply_trial
from .intent import LEADS, MELODY
from .melody import mood_velocity
from .plan import MOODS, SECTION_LABELS, bar_seconds, get_style, mood_strength, mood_tempo

SECTION_VEL = {"up": 1.10, "down": 0.86}      # 段落更热闹 / 更安静时的力度倍数
TEMPO_STEP = {"up": 1.08, "down": 1 / 1.08}
_EDGE = 1e-3                                  # 段落边界容差（秒）：落盘只留 6 位小数


@dataclass
class Refined:
    commands: list[dict] = field(default_factory=list)
    recipe: dict = field(default_factory=dict)
    said: list[str] = field(default_factory=list)       # 每条动作一句人话


def backing_roles(score, recipe: dict) -> dict[str, str]:
    """歌里真有的伴奏角色 {id: 轨道名}。"""
    lib = load_patterns(recipe["style"])
    have = {t.name for t in score.tracks[1:]}
    return {r: role_track_name(lib, r) for r in lib.role_ids() if role_track_name(lib, r) in have}


def _track_of(score, name: str) -> int:
    return next(i for i, t in enumerate(score.tracks) if i > 0 and t.name == name)


def _scaled(note: dict, k: float) -> dict:
    return {**note, "velocity": round(min(1.0, max(0.05, note["velocity"] * k)), 3)}


def _is_off(var: dict) -> bool:
    return var.get("melody_offset") is None and all(e[-1] == "rest" for e in var.get("events") or [])


def _next_variant(lib, role: str, current: str, direction: str) -> str | None:
    """能量往上 / 往下挪一档的变体；不出现的角色只在 up 时登场，从不因 down 消失。"""
    def level(vid):
        var = lib.variant(role, vid)
        return 0 if _is_off(var) else int(var["energy"])

    now = level(current)
    vids = [v for v in lib.role(role)["variants"] if level(v) > 0]
    if direction == "up":
        pool = [v for v in vids if level(v) > now]
        return min(pool, key=lambda v: (level(v), v)) if pool else None
    pool = [v for v in vids if level(v) < now]
    return max(pool, key=lambda v: (level(v), v)) if pool else None


def _section(score, recipe: dict, act: dict, _open) -> tuple[list[dict], str]:
    if not recipe.get("roles"):
        raise ValueError("这首歌没有伴奏，没法按段落改")
    lib = load_patterns(recipe["style"])
    facts = build_arrange_facts(score, pack=recipe["style"], strength=recipe["strength"], melody_track=0,
                                library=lib)
    facts["key"], facts["chords"] = recipe["key"], {"per_bar": recipe["chords"]}
    secs = [s for s in facts["sections"] if s["kind"] in act["kinds"]]
    k = SECTION_VEL[act["direction"]]

    def at(note: dict):
        return next((s for s in secs if s["start"] - _EDGE <= note["start"] < s["end"] - _EDGE), None)

    melody = list(score.tracks[0].notes)
    before = [n.to_dict() for n in melody]
    cmds = [{"op": "set_notes", "track": 0, "value": {"notes": [_scaled(n, k) if at(n) else n for n in before]}}]
    moved = []
    for role, name in backing_roles(score, recipe).items():
        swapped = {}
        for s in secs:
            entry = (recipe["roles"].get(role) or {}).get(str(s["index"]))
            new = _next_variant(lib, role, entry["variant"], act["direction"]) if entry else None
            if new:
                entry["variant"] = new
                res = expand_role_section(lib, facts, s["index"], role, new, fill=entry.get("fill"),
                                          melody_notes=melody)
                swapped[s["index"]] = [n.to_dict() for n in res.notes]
        out = []
        for n in (x.to_dict() for x in score.tracks[_track_of(score, name)].notes):
            s = at(n)
            if s is None:
                out.append(n)                                   # 没说到的段落：原样
            elif s["index"] not in swapped:
                out.append(_scaled(n, k))
        out += [_scaled(n, k) for notes in swapped.values() for n in notes]
        out.sort(key=lambda n: (n["start"], n["pitch_midi"]))
        cmds.append({"op": "set_notes", "track": _track_of(score, name), "value": {"notes": out}})
        if swapped:
            moved.append(name)
    where = "、".join(SECTION_LABELS[x] for x in act["kinds"])
    how = "更热闹了" if act["direction"] == "up" else "更安静了"
    detail = f"，{'、'.join(moved)}换了弹法" if moved else "，弹法没有更合适的可换，只调了力度"
    return cmds, f"{where}{how}{detail}"


def _volume(score, recipe: dict, act: dict, _open) -> tuple[list[dict], str]:
    names = backing_roles(score, recipe)
    cmds, who = [], []
    for role in act["roles"]:
        i = 0 if role == MELODY else _track_of(score, names[role])
        old = float(score.tracks[i].instrument.volume)
        new = round(min(2.0, old * 10 ** (act["delta_db"] / 20)), 4)
        if new != old:
            cmds.append({"op": "set_track_mix", "track": i, "value": {"volume": new}})
            who.append(score.tracks[i].name)
    if not cmds:
        return [], "音量已经到头了，没有再改"
    return cmds, f"{'、'.join(who)}{'调小' if act['delta_db'] < 0 else '调大'}了"


def _mute(score, recipe: dict, act: dict, _open) -> tuple[list[dict], str]:
    names = backing_roles(score, recipe)
    who = [names[r] for r in act["roles"] if score.tracks[_track_of(score, names[r])].mute != act["on"]]
    if not who:
        return [], "已经是这样了，没有再改"
    cmds = [{"op": "set_track_mix", "track": _track_of(score, n), "value": {"mute": act["on"]}} for n in who]
    return cmds, f"{'、'.join(who)}{'拿掉' if act['on'] else '加回来'}了"


def _retime(score, factor: float) -> tuple[list[dict], float]:
    new = round(min(400.0, max(20.0, float(score.tempo) * factor)), 3)
    return [{"op": "set_tempo_remap", "value": {"tempo": new}}], new


def _tempo(score, recipe: dict, act: dict, _open) -> tuple[list[dict], str]:
    old = float(score.tempo)
    cmds, new = _retime(score, TEMPO_STEP[act["direction"]])
    if new == old:
        return [], "速度已经到头了，没有再改"
    recipe["speed"] = recipe["speed"] * new / old
    return cmds, f"整首{'快' if act['direction'] == 'up' else '慢'}了一点（每分钟 {old:.0f} 拍 → {new:.0f} 拍）"


def _mood(score, recipe: dict, act: dict, _open) -> tuple[list[dict], str]:
    old, new = recipe["mood"], act["mood"]
    label = {m["id"]: m["label"] for m in MOODS}[new]
    if old == new:
        return [], f"现在已经是「{label}」了，可以说「整体慢一点」或「副歌更热闹」"
    strengths = load_patterns(recipe["style"]).strengths
    k_back = strengths[mood_strength(new)] / strengths[recipe["strength"]]
    k_mel = mood_velocity(new) / mood_velocity(old)
    cmds = [{"op": "set_notes", "track": i, "value": {
        "notes": [_scaled(n.to_dict(), k_back if i else k_mel) for n in t.notes]}} for i, t in enumerate(score.tracks)]
    ratio = mood_tempo(recipe["style"], new) / mood_tempo(recipe["style"], old)
    cmds += _retime(score, ratio)[0]
    if recipe.get("source"):                     # 自带乐谱的速度跟谱走，情绪带来的快慢要单独记住
        recipe["speed"] *= ratio
    recipe.update(mood=new, strength=mood_strength(new))
    return cmds, f"整首换成了「{label}」"


def _lead(score, recipe: dict, act: dict, open_renderer) -> tuple[list[dict], str]:
    label = LEADS[act["program"]]
    if score.tracks[0].instrument.program == act["program"]:
        return [], f"主旋律已经是{label}了"
    cmds = [{"op": "set_instrument", "track": 0, "value": {"program": act["program"]}}]

    def loudness(s):
        r = open_renderer(s)
        try:
            return active_loudness(r.track(0), r.samplerate)
        finally:
            r.close()

    # 各音色天生响度差很多（竖琴比小提琴轻得多）：推子补上差值，主旋律才不会被盖住
    old, new = loudness(score), loudness(apply_trial(score, cmds))
    if old is not None and new is not None:
        vol = float(score.tracks[0].instrument.volume) * 10 ** ((old - new) / 20)
        cmds.append({"op": "set_track_mix", "track": 0, "value": {"volume": round(min(2.0, max(0.02, vol)), 4)}})
    return cmds, f"主旋律换成了{label}"


_DO = {"section": _section, "volume": _volume, "mute": _mute, "tempo": _tempo, "mood": _mood, "lead": _lead}


def refine(score, recipe: dict, actions: list[dict], open_renderer) -> Refined:
    """依次执行动作 → 命令 + 新配方 + 说明（score 与 recipe 都不被修改）。"""
    out = Refined(recipe=copy.deepcopy(recipe))
    work = score
    for act in actions:
        cmds, said = _DO[act["do"]](work, out.recipe, act, open_renderer)
        work = apply_trial(work, cmds)
        out.commands += cmds
        out.said.append(said)
    return out


def song_view(score, recipe: dict) -> dict:
    """当前这首歌给界面看的信息。"""
    bar = bar_seconds(score.tempo, score.time_signature)
    secs = sorted((b for b in score.bookmarks if b.kind == "section" and b.end is not None), key=lambda b: b.start)
    return {"style": get_style(recipe["style"]).label, "tempo": score.tempo, "meter": score.time_signature,
            "duration": round(max((b.end for b in secs), default=0.0), 3), "seed": recipe["seed"],
            "sections": [{"label": b.label, "bars": round((b.end - b.start) / bar)} for b in secs],
            "tracks": [t.name for t in score.tracks]}
