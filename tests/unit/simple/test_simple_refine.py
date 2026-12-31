"""再说一句 / 换一版：只改说到的地方、撤销后还能接着改、听不懂不乱改。"""

from __future__ import annotations

import json

import pytest

from tsov.simple import intent, recipe as recipes
from tsov.simple.refine import backing_roles, refine

from unit.simple.test_simple_core import FakeRenderer, _midi, empty_score, play, root, run  # noqa: F401
from unit.simple.test_simple_web import FORM, _score, _wait, env  # noqa: F401

KINDS = ["intro", "verse", "pre", "chorus", "outro"]
ROLES = {"e_drums": "鼓组", "bass": "贝斯", "acoustic_guitar": "木吉他", "e_guitar": "清音电吉他", "piano": "钢琴"}


def rules(text, lead="violin"):
    return intent.parse_rules(text, kinds=KINDS, roles=ROLES, lead=lead)


@pytest.mark.parametrize("text,want", [
    ("副歌更热闹", {"do": "section", "kinds": ["chorus"], "direction": "up"}),
    ("预副歌安静一点", {"do": "section", "kinds": ["pre"], "direction": "down"}),
    ("鼓太响了", {"do": "volume", "roles": ["e_drums"], "delta_db": -3.0}),
    ("吉他小声点", {"do": "volume", "roles": ["acoustic_guitar", "e_guitar"], "delta_db": -3.0}),
    ("主旋律听不清", {"do": "volume", "roles": ["melody"], "delta_db": 3.0}),
    ("小提琴太轻了", {"do": "volume", "roles": ["melody"], "delta_db": 3.0}),
    ("把钢琴去掉", {"do": "mute", "roles": ["piano"], "on": True}),
    ("鼓加回来", {"do": "mute", "roles": ["e_drums"], "on": False}),
    ("整体慢一点", {"do": "tempo", "direction": "down"}),
    ("更激烈", {"do": "mood", "mood": "energetic"}),
    ("主旋律换成电钢琴", {"do": "lead", "program": "e_piano"}),
])
def test_rules_understand_common_sentences(text, want):
    assert rules(text) == [want]


@pytest.mark.parametrize("text", ["副歌别太激烈", "不要慢一点", "不够激烈", "桥段更热闹", "加一段说唱", "你好", ""])
def test_rules_give_up_instead_of_guessing(text):
    assert rules(text) == []


def ask(answer, text="x"):
    def post(_):
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    return intent.understand(text, kinds=KINDS, roles=ROLES, lead="violin", mood="standard", key="k", post=post)


def test_ai_answers_are_checked_not_trusted():
    good = {"do": "section", "kinds": ["chorus"], "direction": "down"}
    bad = [{"do": "section", "kinds": ["solo"], "direction": "up"}, {"do": "volume", "roles": ["外星人"], "delta_db": 3},
           {"do": "volume", "roles": ["bass"], "delta_db": 40}, {"do": "volume", "roles": ["bass"], "delta_db": True},
           {"do": "mute", "roles": ["melody"], "on": True}, {"do": "lead", "program": "vst3:x"}, {"do": "mood", "mood": "sad"}, {"do": "rm"}, "x"]
    for b in bad:
        got = ask({"actions": [good, b]})
        assert got.actions == [good] and got.skipped              # 丢掉的部分要说出来
    assert ask({"actions": [], "skipped": "加说唱"}, "副歌更热闹").actions == []   # AI 说做不到，不再用关键词硬猜
    assert ask({"actions": [], "skipped": "加说唱"}).skipped == "加说唱"


@pytest.mark.parametrize("answer", [TimeoutError("timed out"), "你好"])
def test_ai_failure_falls_back_to_rules(answer):
    got = ask(answer, "副歌更热闹")
    assert got.ai is False and got.actions[0]["direction"] == "up"


def song(root, **kw):
    c = run(root, **kw)
    return play(empty_score(), c.commands), c.recipe


def do(score, rec, *actions):
    r = refine(score, rec, list(actions), FakeRenderer)
    return play(score, r.commands), r


@pytest.mark.parametrize("style", ["piano-ballad-duet", "pop-band-standard", "rock-band", "edm-electro-4-4",
                                   "orchestral-basic", "wotaiko-fast-6-8"])
@pytest.mark.parametrize("direction", ["up", "down"])
def test_only_the_named_section_changes(root, style, direction):
    score, rec = song(root, style=style, duration_sec=120)
    before = score.to_dict()
    out, r = do(score, rec, {"do": "section", "kinds": ["chorus"], "direction": direction})
    assert score.to_dict() == before and r.recipe["roles"] is not rec["roles"]   # 传进来的谱和配方都没被动过
    spans = [(b.start, b.end) for b in score.bookmarks if b.label == "副歌"]

    def split(t):
        ins = [any(a - 1e-3 <= n.start < b - 1e-3 for a, b in spans) for n in t.notes]
        return ([n.to_dict() for n, i in zip(t.notes, ins) if i], [n.to_dict() for n, i in zip(t.notes, ins) if not i])

    louder = 0
    for a, b in zip(score.tracks, out.tracks, strict=True):
        assert split(a)[1] == split(b)[1], a.name                 # 副歌以外：逐个音符完全一样
        louder += sum(n["velocity"] for n in split(b)[0]) - sum(n["velocity"] for n in split(a)[0])
    assert (louder > 0) == (direction == "up")
    assert [n.pitch_midi for n in out.tracks[0].notes] == [n.pitch_midi for n in score.tracks[0].notes]


def test_other_actions_touch_only_their_own_thing(root):
    score, rec = song(root, style="pop-band-standard")
    names = backing_roles(score, rec)
    out, r = do(score, rec, {"do": "volume", "roles": ["e_drums"], "delta_db": -6.0})
    for a, b in zip(score.tracks, out.tracks):
        assert a.notes == b.notes
        assert (a.instrument.volume != b.instrument.volume) == (a.name == names["e_drums"])
    assert r.said == ["鼓组调小了"]
    out, r = do(score, rec, {"do": "mute", "roles": ["bass"], "on": True})
    assert [t.name for t in out.tracks if t.mute] == ["贝斯"] and r.said == ["贝斯拿掉了"]
    out, _ = do(score, rec, {"do": "tempo", "direction": "down"})
    assert out.tempo < score.tempo and len(out.tracks[1].notes) == len(score.tracks[1].notes)
    out, _ = do(score, rec, {"do": "lead", "program": "flute"})
    assert out.tracks[0].instrument.program == "flute" and out.tracks[0].notes == score.tracks[0].notes
    out, r = do(score, rec, {"do": "mood", "mood": "gentle"})
    assert r.commands == [] and "已经是" in r.said[0]


def test_changes_stack_after_a_tempo_change(root):
    score, rec = song(root, style="wotaiko-fast-6-8")
    out, r = do(score, rec, {"do": "tempo", "direction": "down"}, {"do": "section", "kinds": ["chorus"], "direction": "down"})
    end = max(b.end for b in out.bookmarks)
    assert max(n.end for t in out.tracks for n in t.notes) <= end + 1e-3 and len(r.said) == 2


def test_recipe_ignores_mixing_but_not_notes(root):
    score, rec = song(root)
    recipes.save(root, score, rec)
    score.tracks[1].instrument.volume = 0.3
    assert recipes.for_score(root, score)["seed"] == rec["seed"]
    score.tracks[1].notes[0].pitch_midi += 1
    assert recipes.for_score(root, score) is None
    recipes.recipe_path(root).write_text("坏", encoding="utf-8")
    assert recipes.for_score(root, score) is None


def refined(c, text):
    r = c.post("/api/projects/p/simple/refine", json={"text": text})
    assert r.status_code == 200, r.text
    return _wait(c)


def test_refine_undo_and_refine_again(env):
    c = env["client"]
    assert c.get("/api/projects/p/simple/song").json()["song"] is None
    c.post("/api/projects/p/simple/compose", data=FORM)
    _wait(c)
    first = _score(c)
    job = refined(c, "副歌安静一点")
    assert job["state"] == "done" and job["result"]["changed"] and "副歌更安静" in job["result"]["notes"][0]
    second = _score(c)
    assert second != first
    c.post("/api/projects/p/undo")
    assert _score(c) == first
    song_now = c.get("/api/projects/p/simple/song").json()["song"]
    assert song_now["preview_url"] is None                        # 旧试听不冒充
    assert refined(c, "副歌安静一点")["state"] == "done" and _score(c) == second


def test_unknown_sentence_changes_nothing(env):
    c = env["client"]
    c.post("/api/projects/p/simple/compose", data=FORM)
    _wait(c)
    before = c.get("/api/projects/p/state").json()
    job = refined(c, "今天天气不错")
    after = c.get("/api/projects/p/state").json()
    assert job["state"] == "failed" and "没听懂" in job["error"]
    assert after["score"] == before["score"] and after["history"] == before["history"]


def test_hand_edited_song_is_refused(env):
    c = env["client"]
    assert c.post("/api/projects/p/simple/refine", json={"text": "慢一点"}).status_code == 409
    c.post("/api/projects/p/simple/compose", data=FORM)
    _wait(c)
    c.post("/api/projects/p/batch", json={"commands": [{"op": "set_notes", "track": 0, "value": {"notes": []}}]})
    for path, body in (("refine", {"text": "慢一点"}), ("again", None)):
        r = c.post(f"/api/projects/p/simple/{path}", json=body)
        assert r.status_code == 409 and "手动改过" in r.json()["error"]
    assert c.post("/api/projects/p/simple/refine", json={"text": " "}).status_code == 400


def test_another_take_keeps_choices_and_undoes_in_one_step(env):
    c = env["client"]
    c.post("/api/projects/p/simple/compose", data=FORM)
    _wait(c)
    refined(c, "主旋律换成长笛")
    refined(c, "整体慢一点")
    before = _score(c)
    assert c.post("/api/projects/p/simple/again").status_code == 200
    assert _wait(c)["state"] == "done"
    after = _score(c)
    assert after["tracks"][0]["notes"] != before["tracks"][0]["notes"]
    assert after["tracks"][0]["instrument"]["program"] == "flute"
    assert after["tempo"] == pytest.approx(before["tempo"], abs=0.01)
    c.post("/api/projects/p/undo")
    assert _score(c) == before


def test_another_take_of_own_score_keeps_melody(env, root):
    f = root / "m.mid"
    _midi(f, [("melody", False, [(72 + i % 5, i * 0.6, i * 0.6 + 0.5) for i in range(64)])])
    c = env["client"]
    form = {**FORM, "style": "pop-band-standard"}
    c.post("/api/projects/p/simple/compose", data=form, files={"file": ("m.mid", f.read_bytes(), "audio/midi")})
    _wait(c)
    before, changed = _score(c), 0
    for _ in range(4):
        c.post("/api/projects/p/simple/again")
        _wait(c)
        now = _score(c)
        assert now["tracks"][0]["notes"] == before["tracks"][0]["notes"]
        changed += now["tracks"][1:] != before["tracks"][1:]
    assert changed
