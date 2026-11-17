"""기능 B: 인물별 앎 추적 (가짜 LLM 사용)."""
from app.adapters import parse
from app.knowledge import XKnowledgeEvent, XKnowledgeScan, XNewSecret, knowers, scan_scene, secrets
from tests.test_core import BASE, FakeLLM, base_store, names
from tests.test_threads import _scene


def K(new=(), learns=(), uses=()):
    return XKnowledgeScan(new_secrets=list(new), learns=list(learns), uses=list(uses))


SPY = XNewSecret(statement="카일은 적국의 첩자다", about="카일", known_by=["카일"], evidence="카일만 아는 사실이었다")


def ev(sid, who, certain=True):
    return XKnowledgeEvent(secret_id=sid, character=who, evidence=f"{who}: 첩자 얘기", certain=certain)


def _with_secret():
    st, raws = base_store(), parse(BASE)
    d = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(new=[SPY])]}))
    return st, raws, d.new_secrets[0]


def test_secret_and_initial_knowers():
    st, _, s = _with_secret()
    n = names(st)
    assert (s.category, s.predicate, s.object, s.subject) == ("secret", "비밀", "카일은 적국의 첩자다", n["카일"])
    assert knowers(s.id, st, 1.01) == {n["카일"]} and [x.id for x in secrets(st)] == [s.id]


def test_use_without_knowing_is_conflict_but_learning_first_is_not():
    st, raws, s = _with_secret()
    n = names(st)
    d = scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]}))
    c = d.conflicts[0]
    assert (c.type, c.source, c.entity, c.existing_fact_ids, c.new_evidence) == ("앎의 모순", "rule", n["레아"], [s.id], "레아: 첩자 얘기")
    assert "카일은 적국의 첩자다" in c.explanation and c.signature
    d = scan_scene(raws[3], _scene(st, 3, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(learns=[ev("K1", "레아")], uses=[ev("K1", "레아")])]}))
    assert d.conflicts == [] and n["레아"] in knowers(s.id, st, 3.01) and n["레아"] not in knowers(s.id, st, 1.02)


def test_uncertain_unknown_id_knower_and_flashback_make_no_conflict():
    st, raws, s = _with_secret()
    scan = K(uses=[ev("K1", "레아", certain=False), ev("K9", "레아"), ev("K1", "카일"), ev("K1", "없는사람")])
    assert scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [scan]})).conflicts == []
    sc = _scene(st, 3, 1)
    sc.is_flashback = True
    assert scan_scene(raws[3], sc, st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]})).conflicts == []


def test_later_learning_is_named_in_explanation():
    st, raws, s = _with_secret()
    scan_scene(raws[3], _scene(st, 3, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(learns=[ev("K1", "레아")])]}))
    d = scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]}))
    assert "3화" in d.conflicts[0].explanation


# ---------------------------------------------------------------------------
# Task 7: 모순 검사 연결
# ---------------------------------------------------------------------------
from app.pipeline import check, mark_intended
from tests.test_core import E, X


def test_check_reports_knowledge_conflict_and_intended_hides_it():
    st, _, s = _with_secret()

    def run():
        llm = FakeLLM([X(["레아"], ents=[E("레아")])], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]})
        return check("레아가 첩자 이야기를 꺼냈다.", "novel", st, llm, 4)
    rep, ov = run()
    assert [c.type for c in rep["conflicts"]] == ["앎의 모순"]
    mark_intended(ov, st, rep["conflicts"][0])
    assert run()[0]["conflicts"] == []


def test_knowledge_scan_failure_does_not_break_check():
    class Boom(FakeLLM):
        def structured(self, system, user, schema, purpose="", model=None, retries=0):
            if schema is XKnowledgeScan:
                raise RuntimeError("timeout")
            return super().structured(system, user, schema, purpose, model, retries)
    st = base_store()
    rep, _ = check("카일이 웃었다.", "novel", st, Boom([X(["카일"], loc="왕궁", ents=[E("카일")])]), 4)
    assert [c.type for c in rep["conflicts"]] == ["사망 후 등장"]


def test_secret_needs_a_secrecy_cue_in_the_scene():
    st, raws = base_store(), parse(BASE)
    plain = XNewSecret(statement="레아는 공주다", about="레아", known_by=["레아", "카일"], evidence="레아는 공주다")
    d = scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [K(new=[plain])]}))
    assert d.new_secrets == [] and secrets(st) == []


def test_intended_knowledge_conflict_stays_hidden_when_quote_changes():
    st, _, s = _with_secret()

    def run(quote):
        use = XKnowledgeEvent(secret_id="K1", character="레아", evidence=quote, certain=True)
        llm = FakeLLM([X(["레아"], ents=[E("레아")])], scripted={XKnowledgeScan: [K(uses=[use])]})
        return check("레아가 첩자 이야기를 꺼냈다.", "novel", st, llm, 4)
    rep, ov = run("레아: 카일은 첩자야")
    mark_intended(ov, st, rep["conflicts"][0])
    assert run("레아: 그 사람, 첩자라며?")[0]["conflicts"] == []


# ---------------------------------------------------------------------------
# 질의응답: 복선·비밀·앎 기록은 설정 사실이 아니므로 근거 목록에 넣지 않는다

def test_qa_context_excludes_annotation_facts():
    from app import qa
    from app.models import XAnswer
    from app.threads import XNewThread, XThreadScan, scan_scene as thread_scan

    st, raws, s = _with_secret()
    scan_scene(raws[3], _scene(st, 3, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(learns=[ev("K1", "레아")])]}))
    thread_scan(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XThreadScan: [XThreadScan(
        new_threads=[XNewThread(title="부러진 반지의 주인", kind="물건", subject="카일", evidence="카일 반지")],
        resolved=[], mentioned=[])]}))
    assert {f.category for f in st.facts()} >= {"secret", "knowledge", "thread"}

    llm = FakeLLM([], scripted={XAnswer: [XAnswer(answer="", cited_fact_ids=[])]})
    qa.answer("카일과 레아는 어떤 사이야?", st, llm)
    prompt = llm.calls[-1][1]
    assert "카일은 적국의 첩자다" not in prompt and "부러진 반지의 주인" not in prompt and " -앎-> " not in prompt
