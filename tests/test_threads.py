"""기능 A: 복선 장부 (가짜 LLM 사용)."""
from app.adapters import parse
from app.store import MemoryStore
from app.threads import XNewThread, XThreadRef, XThreadScan, ledger, open_threads, scan_scene
from tests.test_core import BASE, FakeLLM, base_store, names


def _scene(st, ep, no=1):
    return next(s for s in st.scenes() if (s.episode, s.scene_no) == (ep, no))


def _scan(new=(), resolved=(), mentioned=()):
    return XThreadScan(new_threads=list(new), resolved=list(resolved), mentioned=list(mentioned))


LETTER = XNewThread(title="검은 편지의 발신인", kind="수수께끼", subject="레아", evidence="검은 편지")


def test_thread_opens_then_resolves():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [
        _scan(new=[LETTER]),
        _scan(resolved=[XThreadRef(thread_id="T1", evidence="편지는 카일이 보낸 것이었다")]),
    ]})
    t = scan_scene(raws[0], _scene(st, 1, 1), st, llm).opened[0]
    assert (t.category, t.predicate, t.object, t.valid_to, t.last_episode) == ("thread", "수수께끼", "검은 편지의 발신인", None, 1)
    assert t.subject == names(st)["레아"] and not t.single_valued
    assert [x.id for x in open_threads(st)] == [t.id]
    r = scan_scene(raws[3], _scene(st, 3, 1), st, llm).resolved[0]
    assert r.id == t.id and r.closed_at_episode == 3 and r.valid_to is not None
    assert r.closing_evidence == "편지는 카일이 보낸 것이었다" and open_threads(st) == []


def test_unknown_thread_id_and_duplicate_title_are_ignored():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [
        _scan(new=[LETTER]),
        _scan(new=[LETTER], resolved=[XThreadRef(thread_id="T9", evidence="x")], mentioned=["T7"]),
    ]})
    scan_scene(raws[0], _scene(st, 1, 1), st, llm)
    d = scan_scene(raws[1], _scene(st, 1, 2), st, llm)
    assert (d.opened, d.resolved, d.mentioned) == ([], [], []) and len(open_threads(st)) == 1


def test_ledger_marks_dormant_and_mention_resets():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER]), _scan(mentioned=["T1"])]})
    scan_scene(raws[0], _scene(st, 1, 1), st, llm)
    row = ledger(st, dormant_after=2)["threads"][0]
    assert ledger(st, 2)["current_episode"] == 3
    assert (row["status"], row["opened_episode"], row["dormant_for"], row["is_dormant"]) == ("open", 1, 2, True)
    assert (row["title"], row["kind"], row["entity_name"], row["opened_scene"]) == ("검은 편지의 발신인", "수수께끼", "레아", "1화 #1")
    scan_scene(raws[3], _scene(st, 3, 1), st, llm)
    row = ledger(st, 2)["threads"][0]
    assert (row["last_episode"], row["dormant_for"], row["is_dormant"]) == (3, 0, False)


def test_ledger_on_empty_store_and_dismissed_thread():
    assert ledger(MemoryStore(persist=False), 20) == {"current_episode": 0, "threads": []}
    st, raws = base_store(), parse(BASE)
    t = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER])]})).opened[0]
    t.intended = True
    st.update_fact(t)
    assert ledger(st, 20)["threads"] == [] and open_threads(st) == []


# ---------------------------------------------------------------------------
# Task 2: 구축·검사 연결
# ---------------------------------------------------------------------------
from app.models import XJudgement
from app.pipeline import check
from tests.test_core import E, X


def test_build_and_check_collect_threads_and_keep_them_out_of_judge():
    st = base_store()
    llm = FakeLLM([X(["레아"], ents=[E("레아")])], scripted={XThreadScan: [_scan(new=[LETTER])]})
    rep, ov = check("레아는 검은 편지를 받았다.", "novel", st, llm, 4)
    assert [t["title"] for t in rep["threads"]["opened"]] == ["검은 편지의 발신인"] and rep["threads"]["resolved"] == []
    assert open_threads(st) == [] and len(open_threads(ov)) == 1       # 반영 전에는 기존 그래프에 없다
    ov.commit()
    llm2 = FakeLLM([X(["레아"], ents=[E("레아")])])
    check("레아가 창밖을 보았다.", "novel", st, llm2, 5)
    judge_prompt = next(u for s, u in llm2.calls if s is XJudgement)
    assert "검은 편지의 발신인" not in judge_prompt


def test_thread_scan_failure_does_not_break_check():
    class Boom(FakeLLM):
        def structured(self, system, user, schema, purpose="", model=None, retries=0):
            if schema is XThreadScan:
                raise RuntimeError("rate limit")
            return super().structured(system, user, schema, purpose, model, retries)
    st = base_store()
    rep, _ = check("카일이 웃었다.", "novel", st, Boom([X(["카일"], loc="왕궁", ents=[E("카일")])]), 4)
    assert [c.type for c in rep["conflicts"]] == ["사망 후 등장"] and rep["threads"] == {"opened": [], "resolved": []}


# ---------------------------------------------------------------------------
# Task 3: API
# ---------------------------------------------------------------------------
def test_threads_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, store as store_mod
    st, raws = base_store(), parse(BASE)
    t = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER])]})).opened[0]
    monkeypatch.setattr(store_mod, "_store", st)
    c = TestClient(main.app)
    r = c.get("/api/threads", params={"dormant": 2}).json()
    assert r["dormant_after"] == 2 and [x["is_dormant"] for x in r["threads"]] == [True]
    assert c.post(f"/api/threads/{t.id}/dismiss").json() == {"ok": True}
    assert c.get("/api/threads").json()["threads"] == []
    assert c.post("/api/threads/nope/dismiss").status_code == 404
