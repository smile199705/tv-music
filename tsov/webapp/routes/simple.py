"""一键成曲路由：options / compose / refine（再说一句）/ again（换一版）/ song / progress（轮询）。

- 作业在副本上算完整首歌，最后一次 apply_batch 落地 → 撤销一步即复原
- compose：工程里已有内容时拒绝（409），绝不覆盖；界面会自动改用新工程
- refine / again：只对「一键成曲做的、音符没被手动改过」的歌开放（配方指纹对得上）
- 生成期间工程被改动 → 放弃落地，不覆盖用户的编辑
"""

from __future__ import annotations

import copy
import random
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from ... import staging
from ...arrange import store as arrange_store
from ...host import EditBatch
from ...host.cache import StemStore
from ...simple import intent, recipe as recipes
from ...simple.balance import StemRenderer
from ...simple.compose import compose
from ...simple.plan import DURATIONS, MOODS, STYLES, build_plan
from ...simple.refine import backing_roles, refine, song_view
from ...simple.source import MelodySource, load_melody
from ..helpers import project_state
from ..preview_snapshot import (publish_preview_snapshot_event, read_preview_snapshot_status,
                                save_preview_snapshot_from_wav)
from ..state import WebState

STEPS = (
    ("structure", "安排段落"),
    ("melody", "写主旋律"),
    ("arrange", "配上乐器"),
    ("balance", "平衡音量"),
    ("render", "生成试听"),
)
REFINE_STEPS = (("understand", "听懂你的话"), ("change", "修改曲子"), ("render", "生成试听"))
MAX_UPLOAD = 8 * 1024 * 1024
MAX_TEXT = 200
HAND_EDITED = "这首歌不是一键成曲做的，或者音符被手动改过，不能在这里改。可以在右侧对话里说"
NOT_UNDERSTOOD = "没听懂这句话，曲子没有改动。可以这样说：副歌更热闹、鼓太响了、整体慢一点、主旋律换成钢琴"


class RefineIn(BaseModel):
    text: str


def _has_content(score) -> bool:
    return any(t.notes or getattr(t, "kind", "midi") == "audio" for t in score.tracks)


def _render_preview(engine, proj, out: Path) -> None:
    session = engine.load(proj.score, base_dir=proj.root)
    try:
        engine.render(session, out_wav=str(out), stereo=True, cache=StemStore(proj.root))
    finally:
        session.close()


def _settle_batch(root, ts: str, state: str) -> None:
    arrange_store.update_batch(root, ts, state=state, decided_at=time.time())
    staging.set_state(root, f"arrange:{ts}", state, note="一键成曲")


def register(app: FastAPI) -> None:
    jobs: dict[str, dict] = {}          # 工程名 → 最近一次作业
    jobs_lock = threading.Lock()

    def st() -> WebState:
        return app.state.tsov

    def _start(name: str, step: str, work, check=lambda proj: None) -> dict:
        """登记作业并开后台线程（同一工程同时只跑一个）。"""
        proj = st().get_project(name)
        with jobs_lock:
            cur = jobs.get(name)
            if cur and cur["state"] == "running":
                raise HTTPException(409, "这个工程正在生成，请等它完成")
            check(proj)
            job = {"id": uuid.uuid4().hex[:12], "project": name, "state": "running", "step": step,
                   "error": None, "result": None, "elapsed": None, "_t0": time.monotonic()}
            jobs[name] = job
        base = copy.deepcopy(proj.score)

        def run() -> None:
            try:
                job.update(state="done", result=work(job, proj, base))
            except Exception as e:  # noqa: BLE001 —— 后台线程：一切失败都要让界面看见
                job.update(state="failed", error=str(e.detail if isinstance(e, HTTPException) else e)
                           or type(e).__name__)
            finally:
                job["elapsed"] = round(time.monotonic() - job["_t0"], 1)

        threading.Thread(target=run, daemon=True, name="tsov-simple").start()
        return {"ok": True, "project": name, "job": job["id"]}

    def _land(name: str, base, commands: list[dict], recipe: dict, label: str):
        """一次事务落地（一步撤销）并记下配方；期间工程被改过就放弃。"""
        batch = EditBatch(label="一键成曲")
        for c in commands:
            batch.add(str(c["op"]), track=int(c.get("track", 0)), index=c.get("index"), value=c.get("value"))
        proj = st().get_project(name)
        with proj._lock:
            if proj.score.to_dict() != base.to_dict():
                raise ValueError("生成期间工程被改动过，为了不覆盖你的修改，这次没有写入。请再试一次")
            result = proj.apply_batch(batch, commit_message=label)
            if not result.get("applied") or result.get("errors"):
                raise ValueError("写入工程时出错：" + "；".join(result.get("errors") or ["没有写入任何内容"])[:300])
            recipes.save(proj.root, proj.score, recipe)
        st().bus.publish(name, "diff_applied", {**(result.get("diff") or {}),
                                                "commit": result.get("commit"), "seq": result.get("seq")})
        st().bus.publish(name, "state_updated", project_state(proj))
        return proj

    def _preview(job: dict, proj, notes: list[str]) -> str | None:
        job["step"] = "render"
        try:
            with tempfile.TemporaryDirectory(prefix="tsov-simple-") as tmp:
                wav = Path(tmp) / "mix.wav"
                _render_preview(st().engine(), proj, wav)
                snap = save_preview_snapshot_from_wav(proj, wav, source="simple")
            publish_preview_snapshot_event(st(), proj, snap)
            return snap.get("url")
        except Exception as e:  # noqa: BLE001 —— 曲子已写入，试听失败单独说明
            notes.append(f"曲子已经写好，但试听没有生成（原因：{e}）。可以用上方的播放按钮听")
            return None

    def _renderer(proj):
        engine = st().engine()
        return lambda score: StemRenderer(engine, proj.root, score)

    def _compose_work(opts: dict, source, label: str):
        def work(job: dict, proj, base) -> dict:
            comp = None
            try:
                comp = compose(proj.root, copy.deepcopy(base), name=proj.name, source=source,
                               open_renderer=_renderer(proj), progress=lambda step: job.update(step=step), **opts)
                proj = _land(proj.name, base, comp.commands, comp.recipe, f"{label}：{comp.plan.style.label}")
            except Exception:
                if comp is not None and comp.batch_ts:
                    try:
                        _settle_batch(proj.root, comp.batch_ts, "discarded")
                    except Exception:  # noqa: BLE001 —— 清理失败不掩盖真正原因
                        pass
                raise
            if comp.batch_ts:
                _settle_batch(proj.root, comp.batch_ts, "adopted")
            notes = list(comp.notes)
            url = _preview(job, proj, notes)
            return {"preview_url": url, "notes": notes, "ai_used": comp.ai_used, "changed": True,
                    **song_view(proj.score, comp.recipe)}
        return work

    def _recipe_of(proj) -> dict:
        rec = recipes.for_score(proj.root, proj.score)
        if rec is None:
            raise HTTPException(409, HAND_EDITED)
        return rec

    def _snapshot_url(proj) -> str | None:
        snap = read_preview_snapshot_status(proj)
        return snap["url"] if snap["state"] == "fresh" else None

    @app.get("/api/simple/options")
    def simple_options() -> dict:
        return {"ok": True,
                "styles": [{"id": s.id, "label": s.label, "hint": s.hint, "meter": s.meter} for s in STYLES],
                "moods": list(MOODS), "durations": list(DURATIONS),
                "steps": [{"id": i, "label": label} for i, label in STEPS],
                "refine_steps": [{"id": i, "label": label} for i, label in REFINE_STEPS]}

    @app.post("/api/projects/{name}/simple/compose")
    async def simple_compose(name: str, request: Request) -> dict:
        """表单：style / mood / duration / seed? / file?（.mid，有则用它当主旋律）。"""
        form = await request.form()
        try:
            duration = int(str(form.get("duration") or 120))
            seed = int(str(form.get("seed") or 0)) or random.randint(1, 999_999)
        except ValueError:
            raise HTTPException(400, "时长或编号不是数字") from None
        opts = {"style": str(form.get("style") or ""), "mood": str(form.get("mood") or "standard"),
                "duration_sec": duration, "seed": seed}
        source = None
        try:
            build_plan(opts["style"], mood=opts["mood"], duration_sec=duration, seed=seed)   # 选项先验，立刻报错
            up = form.get("file")
            if getattr(up, "filename", ""):
                data = await up.read()
                if len(data) > MAX_UPLOAD:
                    raise ValueError("乐谱文件太大（最多 8 MB）")
                with tempfile.TemporaryDirectory(prefix="tsov-simple-") as tmp:
                    p = Path(tmp) / "melody.mid"
                    p.write_bytes(data)
                    source = load_melody(p)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

        def check(p) -> None:
            if _has_content(p.score):
                raise HTTPException(409, "这个工程里已经有内容了，请新建一个工程再用一键成曲")

        return _start(name, "structure", _compose_work(opts, source, "一键成曲"), check)

    @app.post("/api/projects/{name}/simple/again")
    def simple_again(name: str) -> dict:
        """换一版：同样的选择，换一个编号重写（撤销一步回到上一版）。"""
        proj = st().get_project(name)
        rec = _recipe_of(proj)
        opts = {"style": rec["style"], "mood": rec["mood"], "duration_sec": rec["duration"],
                "seed": random.randint(1, 999_999), "speed": rec["speed"],
                "lead": proj.score.tracks[0].instrument.program}
        source = MelodySource(**rec["source"]) if rec.get("source") else None
        return _start(name, "structure", _compose_work(opts, source, "换一版"), _recipe_of)

    @app.post("/api/projects/{name}/simple/refine")
    def simple_refine(name: str, body: RefineIn) -> dict:
        """再说一句：只改说到的那一处。"""
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "先说一句想怎么改")
        if len(text) > MAX_TEXT:
            raise HTTPException(400, f"太长了，请控制在 {MAX_TEXT} 个字以内")

        def work(job: dict, proj, base) -> dict:
            rec = recipes.for_score(proj.root, base)
            if rec is None:
                raise ValueError(HAND_EDITED)
            kinds = [k for k, label in intent.SECTION_LABELS.items()
                     if any(b.kind == "section" and b.label == label for b in base.bookmarks)]
            got = intent.understand(text, kinds=kinds, roles=backing_roles(base, rec), mood=rec["mood"],
                                    lead=base.tracks[0].instrument.program)
            if not got.actions:
                raise ValueError(f"这个还做不到：{got.skipped.rstrip('。')}。曲子没有改动" if got.skipped else NOT_UNDERSTOOD)
            job["step"] = "change"
            done = refine(base, rec, got.actions, _renderer(proj))
            notes = list(done.said)
            if got.skipped:
                notes.append(f"这部分还做不到，没有改：{got.skipped}")
            if done.commands:
                proj = _land(name, base, done.commands, done.recipe, f"再说一句：{text[:40]}")
                url = _preview(job, proj, notes)
            else:
                url = _snapshot_url(proj)
            return {"preview_url": url, "notes": notes, "ai_used": got.ai, "changed": bool(done.commands),
                    **song_view(proj.score, done.recipe)}

        return _start(name, "understand", work, _recipe_of)

    @app.get("/api/projects/{name}/simple/song")
    def simple_song(name: str) -> dict:
        """当前工程是不是一首能接着改的一键成曲（刷新页面、撤销之后用）。"""
        proj = st().get_project(name)
        rec = recipes.for_score(proj.root, proj.score)
        if rec is None:
            return {"ok": True, "song": None}
        return {"ok": True, "song": {"preview_url": _snapshot_url(proj), "notes": [], "changed": False,
                                     **song_view(proj.score, rec)}}

    @app.get("/api/projects/{name}/simple/progress")
    def simple_progress(name: str) -> dict:
        job = jobs.get(name)
        if job is None:
            return {"ok": True, "project": name, "state": "idle"}
        return {"ok": True, **{k: v for k, v in job.items() if not k.startswith("_")}}
