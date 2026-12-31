"""一键成曲的「配方」：记下这首歌是怎么来的，好让「再说一句」只改说的那一处。

存在 `<工程>/simple/recipe.json`（原子写），按谱面指纹存多份状态：
- 合成后存第一份；每次「再说一句」改完再存一份
- 撤销 / 重做只改谱面不改配方 → 按当前谱面的指纹找回对应的那一份
  所以撤销一步之后照样能继续「再说一句」，且不会把用户的修改覆盖掉
- 指纹只看音符、轨道名、速度和段落；音量、静音、音色随便调，不影响继续改
- 找不到指纹 = 音符被手动改过（或不是一键成曲做的）→ 不提供改曲
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from ..core.atomic import write_json_atomic

DIR = "simple"
FILE = "recipe.json"
VERSION = 1
KEEP = 24            # 不少于撤销步数（20）


def recipe_path(root) -> Path:
    return Path(root) / DIR / FILE


def fingerprint(score) -> str:
    shape = {"tempo": score.tempo, "meter": score.time_signature,
             "tracks": [[t.name, t.kind, [[n.start, n.end, n.pitch_midi, n.velocity] for n in t.flat_notes()]]
                        for t in score.tracks],
             "sections": [[b.label, b.start, b.end] for b in score.bookmarks if b.kind == "section"]}
    blob = json.dumps(shape, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _read(root) -> dict:
    p = recipe_path(root)
    if not p.is_file():
        return {"version": VERSION, "states": {}, "order": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "states": {}, "order": []}
    if not isinstance(data, dict) or not isinstance(data.get("states"), dict):
        return {"version": VERSION, "states": {}, "order": []}
    data.setdefault("order", [])
    return data


def save(root, score, recipe: dict) -> dict:
    """把 recipe 记在当前谱面指纹下。"""
    fp = fingerprint(score)
    data = _read(root)
    entry = {**recipe, "version": VERSION, "saved_at": round(time.time(), 3)}
    data["states"][fp] = entry
    data["order"] = [x for x in data["order"] if x != fp] + [fp]
    for old in data["order"][:-KEEP]:
        data["states"].pop(old, None)
    data["order"] = data["order"][-KEEP:]
    data["version"] = VERSION
    p = recipe_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(p, data, indent=1)
    return entry


def for_score(root, score) -> dict | None:
    """当前谱面对应的配方；不是一键成曲做的 / 已被手动改过 → None。"""
    r = _read(root)["states"].get(fingerprint(score))
    return r if isinstance(r, dict) and r.get("style") else None