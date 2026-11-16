"""기능 C: 만약에 영향 분석 (가짜 LLM 사용)."""
from app.store import MemoryStore
from app.whatif import XImpactNotes, XWhatIf, analyze, find_impacts, hypothetical_fact
from tests.test_core import FakeLLM, base_store, names


def W(subject, predicate, obj, ep, scene=None, ent=False, ok=True):
    return XWhatIf(understood=ok, subject=subject, predicate=predicate, object=obj, object_is_entity=ent,
                   at_episode=ep, at_scene=scene, restated=f"{subject}의 {predicate}이(가) {ep}화에 {obj}(으)로 바뀐다면")


def test_death_breaks_later_appearances():
    st = base_store()
    h = hypothetical_fact(W("레아", "생사", "사망", 1, 1), st)
    assert (h.subject, h.valid_from, h.category, h.is_change) == (names(st)["레아"], 1.01, "status", True)
    hits = find_impacts(h, st)
    assert [(i["kind"], i["scene_label"]) for i in hits if i["kind"] == "사망 후 등장"] == [("사망 후 등장", "1화 #2"), ("사망 후 등장", "3화 #1")]
    assert {i["kind"] for i in hits} == {"사망 후 등장", "관련 설정"}


def test_value_change_breaks_later_restatement_but_not_later_change():
    st = base_store()
    h = hypothetical_fact(W("레아", "거주지", "북부", 1, 1, ent=True), st)
    assert [(i["kind"], i["scene_label"]) for i in find_impacts(h, st)] == [("값 충돌", "1화 #2")]


def test_analyze_handles_unknown_entity_empty_store_and_not_understood():
    st = base_store()
    for w in (W("없는사람", "생사", "사망", 1), W("레아", "생사", "사망", 1, ok=False)):
        r = analyze("?", st, FakeLLM([], scripted={XWhatIf: [w]}))
        assert r["ok"] is False and r["message"]
    r = analyze("?", MemoryStore(persist=False), FakeLLM([], scripted={XWhatIf: [W("레아", "생사", "사망", 1)]}))
    assert r["ok"] is False


def test_analyze_returns_breaks_by_episode_even_if_explain_fails():
    st = base_store()
    r = analyze("레아가 1화에 죽었다면?", st, FakeLLM([], scripted={XWhatIf: [W("레아", "생사", "사망", 1, 1)]}))
    assert r["ok"] and r["change"]["subject_name"] == "레아" and r["change"]["at"] == "1화 #1"
    assert r["by_episode"] == {"1": 1, "3": 1} and r["entity"] == names(st)["레아"]
    assert all(i["explanation"] for i in r["impacts"])


def test_explain_can_mark_related_fact_as_breaking():
    st = base_store()
    notes = XImpactNotes(notes=[], summary="레아가 1화에서 죽으면 3화의 이사도 성립하지 않습니다.")
    r = analyze("?", st, FakeLLM([], scripted={XWhatIf: [W("레아", "생사", "사망", 1, 1)], XImpactNotes: [notes]}))
    assert r["summary"].startswith("레아가 1화에서") and r["by_episode"] == {"1": 1, "3": 1}


def test_whatif_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, store as store_mod
    monkeypatch.setattr(store_mod, "_store", base_store())
    # 만약에는 공유 LLM(get_llm)의 사용량을 건드리지 않고 자기 인스턴스를 쓴다
    monkeypatch.setattr(main, "get_llm", lambda: (_ for _ in ()).throw(AssertionError("shared llm used")))
    monkeypatch.setattr(main, "LLM", lambda: FakeLLM([], scripted={XWhatIf: [W("레아", "생사", "사망", 1, 1)]}))
    c = TestClient(main.app)
    assert c.post("/api/whatif", json={"question": "  "}).status_code == 400
    r = c.post("/api/whatif", json={"question": "레아가 1화에 죽었다면?"}).json()
    assert r["ok"] and r["by_episode"] == {"1": 1, "3": 1}
