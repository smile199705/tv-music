"""一键成曲编排：选项 → 一份合并命令（不改工程、不渲试听）。

全程在谱面副本上试算，最后只交出一串命令，由调用方用一次 apply_batch 落地——撤销一步即复原。
结构 / 主旋律失败 = 整体失败；配器 / 平衡失败 = 记一条说明，用已有结果继续（不假装成功）。
"""

from __future__ import annotations

import copy
import random
from dataclasses import asdict, dataclass, field, replace

from ..arrange.apply import build_arrange_commands
from ..arrange.decide import decide_quick
from ..arrange.facts import build_arrange_facts
from ..arrange.generate import generate_batch
from ..arrange.library import PatternLibrary, load_patterns
from ..host import EditBatch
from .balance import balance_commands, target_db
from .melody import write_song
from .plan import SongPlan, build_plan, plan_for_score
from .source import MelodySource

MELODY_TRACK = "主旋律"
LLM_TIMEOUT = 35.0        # 只问一次；实测回答 10~22 秒，留够后面平衡与渲染的时间


@dataclass
class Composition:
    plan: SongPlan
    commands: list[dict]
    batch_ts: str | None = None              # 配器批次（落地后由调用方标记已采用）
    ai_used: bool = False
    notes: list[str] = field(default_factory=list)      # 给用户看的说明（降级、来源）
    recipe: dict | None = None                # 这首歌是怎么来的（供「再说一句」只改一处）


def apply_trial(score, commands: list[dict]):
    """命令在副本上执行；任何一条被拒即抛错（自产命令不该有被拒的）。"""
    eb = EditBatch(label="一键成曲试算")
    for c in commands:
        eb.add(str(c["op"]), track=int(c.get("track", 0)), index=c.get("index"), value=c.get("value"))
    out, res = eb.apply(score)
    if res.errors:
        raise ValueError("；".join(res.errors[:3]))
    return out


def base_commands(score, plan: SongPlan, melody: list[dict]) -> list[dict]:
    """清空旧内容 → 写速度、段落、主旋律（主旋律在第 0 轨：工程按第 0 轨判调性）。"""
    cmds: list[dict] = [{"op": "remove_bookmark", "index": i} for i in reversed(range(len(score.bookmarks)))]
    cmds += [{"op": "remove_effect", "index": i, "value": {"target": "master"}}
             for i in reversed(range(len(score.master.effects)))]
    cmds.append({"op": "set_bus_mix", "value": {"name": "master", "volume": 1.0, "pan": 0.0}})
    cmds.append({"op": "add_track", "value": {"name": MELODY_TRACK, "at": 0, "unique": False}})
    cmds += [{"op": "remove_track", "track": i} for i in range(len(score.tracks), 0, -1)]
    cmds.append({"op": "set_tempo", "value": {"tempo": plan.tempo, "time_signature": plan.meter}})
    cmds.append({"op": "set_instrument", "track": 0, "value": {"program": plan.style.program}})
    cmds.append({"op": "set_notes", "track": 0, "value": {"notes": melody}})
    for s in plan.sections:
        cmds.append({"op": "add_bookmark", "value": {
            "scope": "project", "kind": "section", "label": s.label,
            "start": s.start_bar * plan.bar_sec, "end": (s.start_bar + s.bars) * plan.bar_sec}})
    return cmds


def add_fills(plan: dict, facts: dict, lib: PatternLibrary) -> None:
    """选好的方案都不带过门：在进副歌前的那一段段尾补一个鼓过门。"""
    fills = [(fid, str(f.get("role"))) for fid, f in sorted(lib.fills.items(), reverse=True)]
    secs = facts["sections"]
    for cur, nxt in zip(secs, secs[1:]):
        if nxt["kind"] != "chorus":
            continue
        for fid, role in fills:
            entry = (plan["roles"].get(role) or {}).get(str(cur["index"]))
            if entry and not entry.get("fill"):
                entry["fill"] = fid
                break


def vary(plan: dict, lib: PatternLibrary, seed: int) -> None:
    """按种子把一部分弹法换成能量相近的另一种（不让乐器凭空出现或消失）。"""
    rng = random.Random(f"vary|{seed}")
    for role, secs in sorted(plan["roles"].items()):
        variants = lib.role(role)["variants"]
        live = sorted(v for v, d in variants.items()
                      if d.get("melody_offset") is None and any(e[-1] != "rest" for e in d.get("events") or []))
        swap = {v: rng.choice([w for w in live if abs(variants[w]["energy"] - variants[v]["energy"]) <= 1])
                for v in live}
        for entry in secs.values():
            entry["variant"] = swap.get(entry["variant"], entry["variant"])


def compose(root, score, *, name: str, style: str, mood: str, duration_sec: int, seed: int,
            open_renderer, source: MelodySource | None = None, progress=lambda step: None,
            llm_key: str | None = None, lead: str | None = None, speed: float = 1.0) -> Composition:
    """产出合并命令。progress(step)：structure / melody / arrange / balance。

    lead / speed：「换一版」时沿用用户说过的主旋律音色和快慢。
    """
    progress("structure")
    if source is None:
        plan = build_plan(style, mood=mood, duration_sec=duration_sec, seed=seed)
    else:
        plan = plan_for_score(style, mood=mood, seed=seed, tempo=source.tempo, meter=source.meter,
                              bars=source.bars)

    progress("melody")
    if lead:                                     # 换一版时沿用用户挑过的主旋律音色
        plan.style = replace(plan.style, program=lead)
    out = Composition(plan=plan, commands=[], recipe={
        "style": plan.style.id, "mood": plan.mood, "duration": int(duration_sec), "seed": plan.seed,
        "strength": plan.strength, "speed": float(speed),
        "source": asdict(source) if source else None, "key": None, "chords": None, "roles": None})
    song = None
    if source is None:
        song = write_song(plan)
        melody = song.notes
    else:
        melody = source.notes
        extra = f"，其余 {source.skipped_tracks} 条音轨没有使用" if source.skipped_tracks else ""
        out.notes.append(f"主旋律取自乐谱里的「{source.track_name}」{extra}")
    out.commands = base_commands(score, plan, melody)
    work = apply_trial(score, out.commands)

    progress("arrange")
    targets = [target_db(None, None)]
    try:
        lib = load_patterns(plan.style.id)
        facts = build_arrange_facts(work, pack=plan.style.id, strength=plan.strength, melody_track=0,
                                    name=name, library=lib)
        if song is not None:                     # 自己写的歌：调与和弦是已知的，不用猜
            facts["key"] = song.key
            facts["chords"] = {"per_bar": song.chords}
        choice = decide_quick(facts, key=llm_key, library=lib, timeout=LLM_TIMEOUT)
        stats = choice["stats"]
        out.ai_used = stats["source"] != "default"
        if out.ai_used:
            out.notes.append("伴奏的编排由 AI 挑选")
        else:
            out.notes.append(f"这次没有用上 AI，伴奏用的是内置编曲方案（原因：{stats['errors'][0]}）")
            if source is not None:               # 旋律固定、又没有 AI：靠换弹法让每一版不一样
                vary(choice, lib, seed)
        add_fills(choice, facts, lib)
        batch = generate_batch(root, work, pack=plan.style.id, strength=plan.strength, name=name,
                               facts=facts, library=lib, plan=choice)
        out.batch_ts = batch["batch_ts"]
        cmds = build_arrange_commands(list(work.tracks), specs=batch["tracks"], anchor_track=0)["commands"]
        work = apply_trial(work, cmds)
        out.commands += cmds
        targets += [target_db(s["role"], lib.role(s["role"])) for s in batch["tracks"]]
        out.recipe.update(key=facts["key"], chords=facts["chords"]["per_bar"], roles=copy.deepcopy(choice["roles"]))
    except Exception as e:  # noqa: BLE001 —— 配器失败仍交付主旋律，如实说明
        out.notes.append(f"伴奏没有做成，这次只有主旋律（原因：{e}）")

    if abs(speed - 1.0) > 1e-6:
        cmds = [{"op": "set_tempo_remap", "value": {"tempo": round(min(400.0, max(20.0, plan.tempo * speed)), 3)}}]
        work = apply_trial(work, cmds)
        out.commands += cmds

    progress("balance")
    try:
        cmds = balance_commands(work, targets, open_renderer)
        apply_trial(work, cmds)
        out.commands += cmds
    except Exception as e:  # noqa: BLE001
        out.notes.append(f"音量没有自动调好，可能有的乐器偏响或偏轻（原因：{e}）")
    return out
