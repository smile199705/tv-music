"""一键成曲路由：options / compose（后台作业）/ progress（轮询）。

- 作业在副本上算完整首歌，最后一次 apply_batch 落地 → 撤销一步即复原
- 工程里已有内容时拒绝（409），绝不覆盖；界面会自动改用新工程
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

from ... import staging
from ...arrange import store as arrange_store
from ...host import EditBatch
from ...host.cache import StemStore
from ...simple.balance import StemRenderer
from ...simple.compose import compose
from ...simple.plan import DURATIONS, MOODS, STYLES, build_plan
from ...simple.source import load_melody
from ..helpers import project_state
from ..preview_snapshot import publish_preview_snapshot_event, save_preview_snapshot_from_wav
from ..state import WebState

STEPS = (
    ("structure", "安排段落"),
    ("melody", "写主旋律"),
    ("arrange", "配上乐器"),
    ("balance", "平衡音量"),
    ("render", "生成试听"),
)
MAX_UPLOAD = 8 * 1024 * 1024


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

    def _run(job: dict, base: dict, opts: dict, source) -> None:
        name = job["project"]
        comp = None
        try:
            proj = st().get_project(name)
            engine = st().engine()
            comp = compose(proj.root, copy.deepcopy(proj.score), name=name, source=source,
                           open_renderer=lambda s: StemRenderer(engine, proj.root, s),
                           progress=lambda step: job.update(step=step), **opts)
            batch = EditBatch(label="一键成曲")
            for c in comp.commands:
                batch.add(str(c["op"]), track=int(c.get("track", 0)), index=c.get("index"), value=c.get("value"))
            proj = st().get_project(name)
            with proj._lock:
                if proj.score.to_dict() != base:
                    raise ValueError("生成期间工程被改动过，为了不覆盖你的修改，这次没有写入。请再试一次")
                result = proj.apply_batch(batch, commit_message=f"一键成曲：{comp.plan.style.label}")
            if not result.get("applied") or result.get("errors"):
                raise ValueError("写入工程时出错：" + "；".join(result.get("errors") or ["没有写入任何内容"])[:300])
            if comp.batch_ts:
                _settle_batch(proj.root, comp.batch_ts, "adopted")
            st().bus.publish(name, "diff_applied", {**(result.get("diff") or {}),
                                                    "commit": result.get("commit"), "seq": result.get("seq")})
            st().bus.publish(name, "state_updated", project_state(proj))

            job["step"] = "render"
            preview = None
            notes = list(comp.notes)
            try:
                with tempfile.TemporaryDirectory(prefix="tsov-simple-") as tmp:
                    wav = Path(tmp) / "mix.wav"
                    _render_preview(engine, proj, wav)
                    snap = save_preview_snapshot_from_wav(proj, wav, source="simple")
                publish_preview_snapshot_event(st(), proj, snap)
                preview = snap.get("url")
            except Exception as e:  # noqa: BLE001 —— 曲子已写入，试听失败单独说明
                notes.append(f"曲子已经写好，但试听没有生成（原因：{e}）。可以用上方的播放按钮听")
            plan = comp.plan
            job.update(state="done", result={
                "preview_url": preview, "notes": notes, "ai_used": comp.ai_used,
                "style": plan.style.label, "tempo": plan.tempo, "meter": plan.meter,
                "duration": plan.duration_sec, "seed": plan.seed,
                "sections": [{"label": s.label, "bars": s.bars} for s in plan.sections],
                "tracks": [t.name for t in proj.score.tracks]})
        except Exception as e:  # noqa: BLE001 —— 后台线程：一切失败都要让界面看见
            if comp is not None and comp.batch_ts:
                try:
                    _settle_batch(st().project_root(name), comp.batch_ts, "discarded")
                except Exception:  # noqa: BLE001 —— 清理失败不掩盖真正原因
                    pass
            job.update(state="failed", error=str(e.detail if isinstance(e, HTTPException) else e)
                       or type(e).__name__)
        finally:
            job["elapsed"] = round(time.monotonic() - job["_t0"], 1)

    @app.get("/api/simple/options")
    def simple_options() -> dict:
        return {"ok": True,
                "styles": [{"id": s.id, "label": s.label, "hint": s.hint, "meter": s.meter} for s in STYLES],
                "moods": list(MOODS), "durations": list(DURATIONS),
                "steps": [{"id": i, "label": label} for i, label in STEPS]}

    @app.post("/api/projects/{name}/simple/compose")
    async def simple_compose(name: str, request: Request) -> dict:
        """表单：style / mood / duration / seed? / file?（.mid，有则用它当主旋律）。"""
        form = await request.form()
        proj = st().get_project(name)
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
        with jobs_lock:
            cur = jobs.get(name)
            if cur and cur["state"] == "running":
                raise HTTPException(409, "这个工程正在生成，请等它完成")
            if _has_content(proj.score):
                raise HTTPException(409, "这个工程里已经有内容了，请新建一个工程再用一键成曲")
            job = {"id": uuid.uuid4().hex[:12], "project": name, "state": "running", "step": "structure",
                   "error": None, "result": None, "elapsed": None, "_t0": time.monotonic()}
            jobs[name] = job
        base = proj.score.to_dict()
        threading.Thread(target=_run, args=(job, base, opts, source), daemon=True,
                         name="tsov-simple").start()
        return {"ok": True, "project": name, "job": job["id"]}

    @app.get("/api/projects/{name}/simple/progress")
    def simple_progress(name: str) -> dict:
        job = jobs.get(name)
        if job is None:
            return {"ok": True, "project": name, "state": "idle"}
        return {"ok": True, **{k: v for k, v in job.items() if not k.startswith("_")}}
