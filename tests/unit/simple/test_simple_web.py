"""一键成曲 REST：作业全流程（渲染打桩、离线）、一步撤销、拒绝覆盖、失败可见。"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import tsov.arrange.decide as decide_mod
import tsov.simple.intent as intent_mod
import tsov.webapp.routes.simple as simple_routes
from tsov import staging
from tsov.web import create_app

from unit._cleanup import rmtree_force
from unit.simple.test_simple_core import FakeRenderer

FORM = {"style": "piano-ballad-duet", "mood": "gentle", "duration": "60", "seed": "5"}


def _fake_preview(engine, proj, out):
    sf.write(str(out), np.zeros((800, 2)), 8000)


@pytest.fixture()
def env(monkeypatch):
    d = Path("output") / f"simpleweb-{uuid.uuid4().hex[:10]}"
    d.mkdir(parents=True)
    monkeypatch.setattr(decide_mod, "resolve_api_key", lambda *a, **k: "")
    monkeypatch.setattr(intent_mod, "resolve_api_key", lambda *a, **k: "")      # 测试绝不联网
    monkeypatch.setattr(simple_routes, "StemRenderer", lambda engine, root, score: FakeRenderer(score))
    monkeypatch.setattr(simple_routes, "_render_preview", _fake_preview)
    app = create_app(output_dir=d)
    monkeypatch.setattr(app.state.tsov, "_engine", object())
    client = TestClient(app)
    client.post("/api/projects", json={"name": "p"})
    try:
        yield {"app": app, "client": client}
    finally:
        rmtree_force(d)


def _wait(client):
    for _ in range(200):
        r = client.get("/api/projects/p/simple/progress").json()
        if r["state"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("作业没有结束")


def _score(client):
    return client.get("/api/projects/p/state").json()["score"]


def test_options_offer_six_styles(env):
    r = env["client"].get("/api/simple/options").json()
    assert len(r["styles"]) == 6 and [d["sec"] for d in r["durations"]] == [60, 120, 180]
    assert [s["id"] for s in r["steps"]] == ["structure", "melody", "arrange", "balance", "render"]


def test_compose_then_one_undo_restores_empty_project(env):
    c = env["client"]
    before = _score(c)
    assert c.get("/api/projects/p/simple/progress").json()["state"] == "idle"
    assert c.post("/api/projects/p/simple/compose", data=FORM).status_code == 200
    job = _wait(c)
    assert job["state"] == "done", job
    assert "_t0" not in job
    assert job["result"]["tracks"] == ["主旋律", "钢琴", "弦乐铺底"]
    assert c.get(job["result"]["preview_url"]).status_code == 200
    root = env["app"].state.tsov.project_root("p")
    assert staging.list_items(root)["counts"] == {"pending": 0, "adopted": 1, "discarded": 0}
    c.post("/api/projects/p/undo")
    state = c.get("/api/projects/p/state").json()
    assert state["score"] == before and state["history"]["can_undo"] is False


def test_never_overwrites_existing_music(env):
    c = env["client"]
    c.post("/api/projects/p/simple/compose", data=FORM)
    _wait(c)
    r = c.post("/api/projects/p/simple/compose", data=FORM)
    assert r.status_code == 409 and "已经有内容" in r.json()["error"]


def test_edit_during_generation_is_kept(env, monkeypatch):
    c = env["client"]
    real = simple_routes.compose

    def slow(*a, **k):
        out = real(*a, **k)
        c.post("/api/projects/p/batch", json={"commands": [{"op": "set_tempo", "value": {"tempo": 99}}]})
        return out

    monkeypatch.setattr(simple_routes, "compose", slow)
    c.post("/api/projects/p/simple/compose", data=FORM)
    job = _wait(c)
    assert job["state"] == "failed" and "被改动过" in job["error"]
    s = _score(c)
    assert s["tempo"] == 99 and not s["tracks"][0]["notes"]
    root = env["app"].state.tsov.project_root("p")
    assert staging.list_items(root)["counts"]["discarded"] == 1


def test_preview_failure_keeps_song_and_says_so(env, monkeypatch):
    def boom(*a):
        raise RuntimeError("磁盘满")

    monkeypatch.setattr(simple_routes, "_render_preview", boom)
    c = env["client"]
    c.post("/api/projects/p/simple/compose", data=FORM)
    job = _wait(c)
    assert job["state"] == "done" and job["result"]["preview_url"] is None
    assert any("磁盘满" in n for n in job["result"]["notes"])


@pytest.mark.parametrize("patch", [{"style": "nope"}, {"mood": "nope"}, {"duration": "7"}, {"duration": "x"}])
def test_bad_options_rejected_up_front(env, patch):
    r = env["client"].post("/api/projects/p/simple/compose", data={**FORM, **patch})
    assert r.status_code == 400 and r.json()["error"]
    assert env["client"].get("/api/projects/p/simple/progress").json()["state"] == "idle"


def test_unreadable_upload_rejected(env):
    r = env["client"].post("/api/projects/p/simple/compose", data=FORM,
                           files={"file": ("a.mid", b"nope", "audio/midi")})
    assert r.status_code == 400 and "读不出来" in r.json()["error"]
