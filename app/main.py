"""FastAPI 서버.  실행: uvicorn app.main:app --reload"""
from __future__ import annotations

import logging
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import branching, config, pipeline, qa, store as store_mod, threads, whatif
from .llm import LLM, get_llm

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
app = FastAPI(title="Over the Han-Gang")
STATIC = config.ROOT / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

JOBS: dict[str, dict[str, Any]] = {}
CHECKS: dict[str, dict[str, Any]] = {}
LOCK = threading.Lock()  # 그래프 쓰기는 한 번에 하나만


def run_job(fn) -> str:
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"status": "running", "progress": 0.0, "message": "시작", "result": None, "error": None}

    def progress(msg, p):
        JOBS[jid].update(message=msg, progress=round(p, 3))

    def target():
        try:
            with LOCK:
                JOBS[jid]["result"] = fn(progress)
            JOBS[jid]["status"] = "done"
        except Exception as e:
            traceback.print_exc()
            JOBS[jid].update(status="error", error=str(e))

    threading.Thread(target=target, daemon=True).start()
    return jid


class BuildReq(BaseModel):
    text: str
    format: str = "novel"
    reset: bool = True


class CheckReq(BaseModel):
    text: str
    format: str = "novel"
    episode: int = 1
    use_llm: bool = True


class QAReq(BaseModel):
    question: str


class IntendedReq(BaseModel):
    conflict_id: str


@app.get("/")
def landing():
    # 처음 여는 소개 화면. 화면을 고친 뒤 브라우저가 예전 화면을 보여 주지 않도록 캐시하지 않는다
    return FileResponse(STATIC / "landing.html", headers={"Cache-Control": "no-store"})


@app.get("/app")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def status():
    s = store_mod.get_store()
    return {"backend": s.kind, "warning": store_mod.store_warning, "model": config.LLM_MODEL,
            "has_key": bool(config.OPENAI_API_KEY), "entities": len(s.entities()), "facts": len(s.facts()),
            "scenes": len(s.scenes())}


@app.get("/api/sample/{name}")
def sample(name: str):
    p = config.DATA_DIR / Path(name).name
    if not p.exists():
        raise HTTPException(404)
    return {"text": p.read_text(encoding="utf-8")}


@app.post("/api/build")
def build(req: BuildReq):
    def fn(progress):
        llm = get_llm()
        llm.reset_usage()
        r = pipeline.build(req.text, req.format, store_mod.get_store(), llm, req.reset, progress)
        r["usage"] = llm.usage.to_dict()
        return r
    return {"job_id": run_job(fn)}


@app.post("/api/check")
def check(req: CheckReq):
    def fn(progress):
        llm = get_llm()
        llm.reset_usage()
        rep, ov = pipeline.check(req.text, req.format, store_mod.get_store(), llm, req.episode, req.use_llm, progress)
        cid = uuid.uuid4().hex[:8]
        CHECKS[cid] = {"overlay": ov, "conflicts": {c.id: c for c in rep["conflicts"]}}
        names = {e.id: e.name for e in ov.entities()}
        facts = {f.id: f for f in ov.facts()}
        scenes = {s.id: s for s in ov.scenes()}

        def fact_info(fid):
            f = facts.get(fid)
            if not f:
                return None
            s = scenes.get(f.scene_id)
            return {"id": f.id, "episode": f.episode, "scene": s.label if s else "", "evidence": f.evidence,
                    "triple": f"{names.get(f.subject, f.subject)} -{f.predicate}-> "
                              f"{names.get(f.object, f.object) if f.object_is_entity else f.object}"}

        out = []
        for c in rep["conflicts"]:
            d = c.to_dict()
            d["entity_name"] = names.get(c.entity, "") if c.entity else ""
            d["existing"] = [x for x in map(fact_info, c.existing_fact_ids) if x]
            d["new"] = [x for x in map(fact_info, c.new_fact_ids) if x]
            out.append(d)
        return {"check_id": cid, "conflicts": out, "scenes": [s.to_dict() for s in rep["scenes"]],
                "seconds": rep["seconds"], "usage": llm.usage.to_dict(), "threads": rep["threads"]}
    return {"job_id": run_job(fn)}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    if jid not in JOBS:
        raise HTTPException(404)
    return JOBS[jid]


@app.post("/api/check/{cid}/intended")
def intended(cid: str, req: IntendedReq):
    ck = CHECKS.get(cid)
    if not ck or req.conflict_id not in ck["conflicts"]:
        raise HTTPException(404, "검사 결과를 찾을 수 없습니다.")
    pipeline.mark_intended(ck["overlay"], store_mod.get_store(), ck["conflicts"][req.conflict_id])
    return {"ok": True}


@app.post("/api/check/{cid}/commit")
def commit(cid: str):
    ck = CHECKS.pop(cid, None)
    if not ck:
        raise HTTPException(404, "검사 결과를 찾을 수 없습니다(이미 반영했거나 서버가 재시작됨).")
    with LOCK:
        ck["overlay"].commit()
    return {"ok": True}


@app.get("/api/graph")
def graph():
    s = store_mod.get_store()
    return {"entities": [e.to_dict() for e in s.entities()],
            "facts": [f.to_dict() for f in s.facts()],
            "scenes": [{k: v for k, v in sc.to_dict().items() if k != "text"} for sc in s.scenes()]}


@app.post("/api/qa")
def ask(req: QAReq):
    try:
        return qa.answer(req.question, store_mod.get_store(), get_llm())
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/threads")
def thread_ledger(dormant: int | None = None):
    after = dormant if dormant is not None and dormant >= 1 else config.THREAD_DORMANT_EPISODES
    return {**threads.ledger(store_mod.get_store(), after), "dormant_after": after}


@app.post("/api/threads/{fact_id}/dismiss")
def thread_dismiss(fact_id: str):
    """작가가 '복선 아님'으로 표시: 장부에서 뺀다(의도됨 표시와 같은 방식)."""
    s = store_mod.get_store()
    f = next((x for x in s.facts() if x.id == fact_id and x.category == "thread"), None)
    if f is None:
        raise HTTPException(404, "복선을 찾을 수 없습니다.")
    with LOCK:
        f.intended = True
        s.update_fact(f)
        s.save()
    return {"ok": True}


class WhatIfReq(BaseModel):
    question: str


@app.post("/api/whatif")
def what_if(req: WhatIfReq):
    if not req.question.strip():
        raise HTTPException(400, "질문을 입력해 주세요.")
    # 공유 LLM 의 사용량을 초기화하면 동시에 돌던 구축·검사의 집계가 틀어지므로 따로 만든다
    llm = LLM()
    try:
        r = whatif.analyze(req.question.strip(), store_mod.get_store(), llm)
    except Exception as e:
        raise HTTPException(500, str(e))
    if getattr(llm, "usage", None) is not None:
        r["usage"] = llm.usage.to_dict()
    return r


class BranchReq(BaseModel):
    text: str


@app.post("/api/branch")
def branch(req: BranchReq):
    def fn(progress):
        llm = get_llm()
        llm.reset_usage()
        r = branching.verify(req.text, llm, progress)
        r["usage"] = llm.usage.to_dict()
        return r
    return {"job_id": run_job(fn)}


@app.post("/api/reset")
def reset():
    s = store_mod.get_store()
    with LOCK:
        s.reset()
        s.clear_meta()
    return {"ok": True}
