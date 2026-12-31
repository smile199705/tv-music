"""「再说一句」的意图：一句话 → 白名单动作（最多三条）。

动作只有六种，范围外的一律不猜：
- section  {kinds, direction}   指定段落更热闹（up）/ 更安静（down）
- volume   {roles, delta_db}    某件（几件）乐器调大 / 调小
- mute     {roles, on}          拿掉某件伴奏乐器（on=true）/ 加回来（false）
- tempo    {direction}          整首快一点（up）/ 慢一点（down）
- mood     {mood}               整首换情绪
- lead     {program}            主旋律换音色

AI 先解析（逐条校验，不合格就丢）；AI 不可用时才用关键词规则。规则遇到「别 / 不要」
这类否定说法直接放弃——关键词分不清「更激烈」和「别太激烈」，宁可说没听懂也不改反。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..llm_client import chat_post_json, extract_json_object, resolve_api_key, resolve_model
from .plan import MOODS, SECTION_LABELS

INTENT_TIMEOUT = 20.0
MAX_ACTIONS = 3
MELODY = "melody"
STEP_DB = 3.0

# 主旋律可换的音色：GM 名 → 中文名
LEADS = {
    "piano": "钢琴", "e_piano": "电钢琴", "violin": "小提琴", "cello": "大提琴", "flute": "长笛",
    "clarinet": "单簧管", "oboe": "双簧管", "trumpet": "小号", "harp": "竖琴", "guitar_acoustic": "木吉他",
    "guitar_clean": "电吉他", "synth_lead": "合成器",
}

_NEGATIVE = ("别", "不要", "不想", "不用", "没那么", "不够", "不是")
_UP = ("激烈", "热闹", "有劲", "带劲", "丰富", "饱满", "燃", "炸")
_DOWN = ("安静", "轻柔", "柔和", "温柔", "简单", "收一点", "弱一点", "轻一点")
_LOUD = ("太响", "太大", "太重", "太吵", "太突出", "小声", "小一点", "小点", "轻一点", "轻点")
_FAINT = ("太小", "太轻", "听不清", "听不见", "听不到", "大声", "大一点", "大点", "响一点", "突出一点")
_REMOVE = ("去掉", "拿掉", "删掉", "关掉")
_RESTORE = ("加回来", "放回来", "恢复")
_FAST = ("快一点", "快点", "快些", "加快")
_SLOW = ("慢一点", "慢点", "慢些", "放慢")
_FAMILIES = ("鼓", "贝斯", "吉他", "钢琴", "弦乐", "合成器", "风琴", "竖琴", "圆号", "小号", "长笛", "单簧管")


@dataclass
class Understood:
    actions: list[dict] = field(default_factory=list)
    ai: bool = False
    skipped: str = ""            # 这句话里做不到的部分（AI 指出；要如实告诉用户）


def _has(text: str, words) -> bool:
    return any(w in text for w in words)


def _kinds(text: str) -> list[str]:
    out = []
    for kind, label in sorted(SECTION_LABELS.items(), key=lambda kv: -len(kv[1])):   # 先认「预副歌」再认「副歌」
        if label in text:
            out.append(kind)
            text = text.replace(label, "")
    return out


def _roles(text: str, roles: dict[str, str], lead: str) -> list[str]:
    exact = [r for r, name in roles.items() if name in text]
    if exact:
        return exact
    if "旋律" in text or (LEADS.get(lead) and LEADS[lead] in text):
        return [MELODY]
    for fam in _FAMILIES:
        if fam in text:
            return [r for r, name in roles.items() if fam in name]
    return []


def parse_rules(text: str, *, kinds: list[str], roles: dict[str, str], lead: str) -> list[dict]:
    """关键词兜底：只认说法明确的一件事。"""
    if _has(text, _NEGATIVE):
        return []
    said = _kinds(text)
    who = _roles(text, roles, lead)
    if who and who != [MELODY] and _has(text, _REMOVE) != _has(text, _RESTORE):
        return [{"do": "mute", "roles": who, "on": _has(text, _REMOVE)}]
    if who and _has(text, _LOUD) != _has(text, _FAINT):
        return [{"do": "volume", "roles": who, "delta_db": -STEP_DB if _has(text, _LOUD) else STEP_DB}]
    if said:
        up, down = _has(text, _UP), _has(text, _DOWN)
        hit = [k for k in said if k in kinds]
        return [{"do": "section", "kinds": hit, "direction": "up" if up else "down"}] if hit and up != down else []
    if _has(text, ("换成", "改成", "改用", "为主")):
        for prog, label in sorted(LEADS.items(), key=lambda kv: -len(kv[1])):
            if label in text:
                return [{"do": "lead", "program": prog}]
    if who:
        return []
    if _has(text, _FAST) != _has(text, _SLOW):
        return [{"do": "tempo", "direction": "up" if _has(text, _FAST) else "down"}]
    if _has(text, _UP) != _has(text, _DOWN):
        return [{"do": "mood", "mood": "energetic" if _has(text, _UP) else "gentle"}]
    return []


def check(raw, *, kinds: list[str], roles: dict[str, str]) -> dict | None:
    """校验一条 AI 动作：合格 → 规范形状；不合格 → None（不修补）。"""
    if not isinstance(raw, dict):
        return None
    do = raw.get("do")
    if do in ("section", "tempo") and raw.get("direction") not in ("up", "down"):
        return None
    if do == "tempo":
        return {"do": do, "direction": raw["direction"]}
    if do == "section":
        ks = raw.get("kinds")
        ok = isinstance(ks, list) and ks and all(k in kinds for k in ks)
        return {"do": do, "kinds": list(dict.fromkeys(ks)), "direction": raw["direction"]} if ok else None
    if do == "volume":
        rs, db = raw.get("roles"), raw.get("delta_db")
        ok = (isinstance(rs, list) and rs and all(r == MELODY or r in roles for r in rs)
              and isinstance(db, (int, float)) and not isinstance(db, bool) and 1 <= abs(db) <= 9)
        return {"do": do, "roles": list(dict.fromkeys(rs)), "delta_db": float(db)} if ok else None
    if do == "mute":
        rs = raw.get("roles")
        ok = isinstance(rs, list) and rs and all(r in roles for r in rs) and isinstance(raw.get("on"), bool)
        return {"do": do, "roles": list(dict.fromkeys(rs)), "on": raw["on"]} if ok else None
    if do == "mood":
        return {"do": do, "mood": raw["mood"]} if raw.get("mood") in {m["id"] for m in MOODS} else None
    if do == "lead":
        return {"do": do, "program": raw["program"]} if raw.get("program") in LEADS else None
    return None


_PROMPT = (
    "你是编曲软件的指令解析器。用户不懂乐理，对一首刚做好的歌说了一句修改要求，你把它翻译成动作。"
    "只输出一个 JSON 对象：{\"actions\":[...],\"skipped\":\"\"}，不要解释。\n"
    "动作只有六种（最多三条）：\n"
    "{\"do\":\"section\",\"kinds\":[\"chorus\"],\"direction\":\"up\"}  指定段落更热闹 up / 更安静 down\n"
    "{\"do\":\"volume\",\"roles\":[\"<角色 id>\"],\"delta_db\":-3}  乐器调小（负）/ 调大（正）；一点=3，很多=6\n"
    "{\"do\":\"mute\",\"roles\":[\"<角色 id>\"],\"on\":true}  去掉伴奏乐器 true / 加回来 false（主旋律不能去掉）\n"
    "{\"do\":\"tempo\",\"direction\":\"down\"}  整首快一点 up / 慢一点 down\n"
    "{\"do\":\"mood\",\"mood\":\"gentle\"}  整首换情绪\n"
    "{\"do\":\"lead\",\"program\":\"violin\"}  主旋律换音色\n"
    "规则：kinds、roles、mood、program 只能用用户消息里给出的 id；注意否定（「别太激烈」是 down）；"
    "六种动作都做不到的要求不要硬凑，用不超过 20 个字的中文写进 skipped；不是修改要求或看不懂，就给空的 actions 和空的 skipped。"
)


def understand(text: str, *, kinds: list[str], roles: dict[str, str], lead: str, mood: str,
               key: str | None = None, post=None, timeout: float = INTENT_TIMEOUT) -> Understood:
    """roles = 歌里真有的伴奏角色 {id: 轨道名}；lead = 当前主旋律音色。"""
    text = str(text or "").strip()
    key = key if key is not None else resolve_api_key()
    if key or post is not None:
        ask = {"说的话": text, "sections": {k: SECTION_LABELS[k] for k in kinds},
               "roles": {MELODY: f"主旋律（{LEADS.get(lead, '当前音色')}）", **roles},
               "moods": {m["id"]: m["label"] for m in MOODS}, "现在的情绪": mood, "programs": LEADS}
        try:
            if post is not None:
                answer = post(ask)
            else:
                resp = chat_post_json({"model": resolve_model(), "temperature": 0.0,
                                       "messages": [{"role": "system", "content": _PROMPT},
                                                    {"role": "user", "content": json.dumps(ask, ensure_ascii=False)}]},
                                      api_key=key or "", timeout=timeout)
                answer = resp["choices"][0]["message"]["content"]
            data = extract_json_object(str(answer))
            raw = data.get("actions")
            if isinstance(raw, list):
                good = [a for a in (check(x, kinds=kinds, roles=roles) for x in raw[:MAX_ACTIONS]) if a]
                skipped = str(data.get("skipped") or "").strip()[:60]
                if good and len(good) < len(raw) and not skipped:
                    skipped = "其中一部分"
                return Understood(good, True, skipped)
        except Exception:  # noqa: BLE001 —— 超时 / 断网 / 答非所问 → 关键词兜底
            pass
    return Understood(parse_rules(text, kinds=kinds, roles=roles, lead=lead))
