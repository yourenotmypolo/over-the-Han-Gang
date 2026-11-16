"""LLM 없이 규칙·시간축 로직을 검증하는 테스트 (가짜 LLM 사용).  실행: python -m pytest -q"""
from app.adapters import parse
from app.models import Extraction, XEntity, XFact, XJudgement, XMergeDecision, XScene
from app.pipeline import check, ingest_scene, mark_intended
from app.store import MemoryStore


class FakeLLM:
    """extractions: Extraction 응답 큐. scripted: {스키마 클래스: [응답, ...]} 로 다른 호출의 응답을 정한다."""

    def __init__(self, extractions, scripted=None):
        self.q = list(extractions)
        self.scripted = {k: list(v) for k, v in (scripted or {}).items()}
        self.calls = []  # [(스키마, user 프롬프트)]

    def structured(self, system, user, schema, purpose="", model=None, retries=0):
        self.calls.append((schema, user))
        if self.scripted.get(schema):
            return self.scripted[schema].pop(0)
        # 순환 import 를 피하려고 이름으로 비교: 응답을 정하지 않은 주석 호출은 빈 결과
        if schema.__name__ == "XThreadScan":
            return schema(new_threads=[], resolved=[], mentioned=[])
        if schema.__name__ == "XKnowledgeScan":
            return schema(new_secrets=[], learns=[], uses=[])
        if schema is Extraction:
            return self.q.pop(0)
        if schema is XJudgement:
            return XJudgement(conflicts=[], rule_suggestions=[])
        if schema is XMergeDecision:
            return XMergeDecision(same_entity=False, reason="")
        raise AssertionError(schema)

    def embed(self, texts):
        raise RuntimeError("no embeddings in tests")


def E(name, t="인물", aliases=()):
    return XEntity(name=name, type=t, aliases=list(aliases), description="")


def F(s, p, o, cat="attribute", single=True, change=False, ent=False, ev=""):
    return XFact(subject=s, predicate=p, object=o, object_is_entity=ent, category=cat, single_valued=single,
                 is_change=change, evidence=ev or f"{s} {p} {o}")


def X(chars, loc=None, tk=None, fb=False, fb_ep=None, ents=(), facts=()):
    return Extraction(scene=XScene(is_flashback=fb, flashback_to_episode=fb_ep, time_key=tk, location=loc,
                                   characters_present=list(chars)), entities=list(ents), facts=list(facts))


BASE = """# 1화
건국제 첫날 밤, 레아와 카일이 왕궁에 있었다.
***
레아는 수도에 산다.
# 2화
카일이 죽었다.
# 3화
레아는 북부로 이사했다.
"""


def base_store():
    st = MemoryStore(persist=False)
    st.clear_meta = lambda: None
    st.add_intended = lambda sig: st.__dict__.setdefault("_int", set()).add(sig)
    st.intended_signatures = lambda: st.__dict__.get("_int", set())
    llm = FakeLLM([
        X(["레아", "카일"], loc="왕궁", tk="건국제 첫날 밤",
          ents=[E("레아", aliases=["레아 공주"]), E("카일"), E("왕궁", "장소")],
          facts=[F("레아", "눈색", "갈색"), F("카일", "생사", "생존", "status")]),
        X(["레아"], ents=[E("레아"), E("수도", "장소")], facts=[F("레아", "거주지", "수도", "status", ent=True)]),
        X([], ents=[E("카일")], facts=[F("카일", "생사", "사망", "status", change=True)]),
        X(["레아"], ents=[E("레아"), E("북부", "장소")],
          facts=[F("레아", "거주지", "북부", "status", change=True, ent=True)]),
    ])
    for raw in parse(BASE):
        ingest_scene(raw, st, llm)
    return st


def names(st):
    return {e.name: e.id for e in st.entities()}


def test_adapter_novel_and_script():
    raws = parse(BASE)
    assert [(r.episode, r.scene_no) for r in raws] == [(1, 1), (1, 2), (2, 1), (3, 1)]
    sc = parse("1화\nS#1. 왕궁 - 밤\n대사\nS#2. 숲 - 낮\n대사2\n2화\nS#1. 성\n끝", "script")
    assert [(r.episode, r.scene_no) for r in sc] == [(1, 1), (1, 2), (2, 1)]


def test_temporal_change_closes_previous_value():
    st = base_store()
    n = names(st)
    res = [f for f in st.facts() if f.subject == n["레아"] and f.predicate == "거주지"]
    old = next(f for f in res if f.object == n["수도"])
    new = next(f for f in res if f.object == n["북부"])
    assert old.valid_to == new.valid_from and old.closed_at_episode == 3
    alive = next(f for f in st.facts() if f.subject == n["카일"] and f.object == "생존")
    assert alive.valid_to is not None  # 사망으로 생존 기간이 닫힘
    assert "레아 공주" in st.get_entity(n["레아"]).aliases


def _check(st, text, ex, ep=4):
    rep, ov = check(text, "novel", st, FakeLLM([ex]), ep)
    return rep["conflicts"], ov


def test_dead_character_appears():
    st = base_store()
    cs, _ = _check(st, "카일이 웃었다.", X(["카일"], loc="왕궁", ents=[E("카일")]))
    assert [c.type for c in cs] == ["사망 후 등장"]


def test_flashback_is_not_conflict():
    st = base_store()
    cs, _ = _check(st, "어린 시절, 카일이 웃었다.", X(["카일"], loc="왕궁", fb=True, ents=[E("카일")]))
    assert cs == []


def test_single_value_conflict_and_alias_resolution():
    st = base_store()
    cs, _ = _check(st, "레아 공주의 푸른 눈.", X(["레아 공주"], ents=[E("레아 공주")], facts=[F("레아 공주", "눈동자 색", "푸른색")]))
    assert [c.type for c in cs] == ["단일값 속성 충돌"]


def test_described_change_is_not_conflict():
    st = base_store()
    cs, _ = _check(st, "레아는 남부로 이사했다.",
                   X(["레아"], ents=[E("레아"), E("남부", "장소")],
                     facts=[F("레아", "거주지", "남부", "status", change=True, ent=True)]))
    assert cs == []


def test_old_residence_is_conflict_after_move():
    st = base_store()
    cs, _ = _check(st, "수도의 집에 사는 레아.",
                   X(["레아"], ents=[E("레아"), E("수도", "장소")], facts=[F("레아", "거주지", "수도", "status", ent=True)]))
    assert [c.type for c in cs] == ["단일값 속성 충돌"]


def test_same_time_two_places():
    st = base_store()
    cs, _ = _check(st, "건국제 첫날 밤, 레아는 숲에 있었다.",
                   X(["레아"], loc="북쪽 숲", tk="건국제 첫날 밤", ents=[E("레아"), E("북쪽 숲", "장소")]))
    assert [c.type for c in cs] == ["동시 위치 충돌"]


def test_intended_is_excluded_and_check_does_not_touch_graph():
    st = base_store()
    before = len(st.facts())
    ex = lambda: X(["카일"], loc="왕궁", ents=[E("카일")])
    cs, ov = _check(st, "카일이 웃었다.", ex())
    assert len(st.facts()) == before  # 검사만으로는 그래프가 바뀌지 않음
    mark_intended(ov, st, cs[0])
    cs2, _ = _check(st, "카일이 웃었다.", ex())
    assert cs2 == []
    ov.commit()
    assert len(st.facts()) > before


def test_two_stage_entity_resolution():
    st = MemoryStore(persist=False)

    class EmbLLM(FakeLLM):
        def embed(self, texts):
            return [[1.0, 0.0] if ("카일" in t or "기사" in t) else [0.0, 1.0] for t in texts]

        def structured(self, system, user, schema, purpose="", model=None, retries=0):
            if schema is XMergeDecision:
                return XMergeDecision(same_entity=True, reason="같은 기사단장")
            return super().structured(system, user, schema, purpose)

    from app.models import XEntity as XE
    llm = EmbLLM([
        X(["카일"], ents=[XE(name="카일", type="인물", aliases=[], description="왕실 기사단장")]),
        X(["단장님"], ents=[XE(name="단장님", type="인물", aliases=[], description="흉터가 있는 기사")]),
    ])
    for raw in parse("# 1화\n카일\n# 2화\n단장님"):
        ir = ingest_scene(raw, st, llm)
    assert len([e for e in st.entities() if e.type == "인물"]) == 1
    assert "단장님" in st.entities()[0].aliases and ir.merges[0]["merged"]

# ---------------------------------------------------------------------------
# 기능 4: 분기 시나리오 (Ink 파싱 + 도달 가능성)
# ---------------------------------------------------------------------------
from app.branching import find_branch_conflicts, parse_ink
from app.models import Fact, Scene

INK = """-> a
=== a ===
시작
* [왼쪽] 왼쪽으로 갔다.
    -> left
* [오른쪽] -> right
=== left ===
카일이 죽었다.
-> end
=== right ===
카일이 웃었다.
-> end
=== end ===
카일이 말했다.
-> END
=== orphan ===
아무도 오지 않는 곳.
"""


def test_ink_parse_and_reachability():
    g = parse_ink(INK)
    assert g.start == "(시작)"
    r = g.reachable_from(g.start)
    assert {"a", "left", "right", "end"} <= set(r) and "orphan" not in r
    assert [c for _, _, c in r["left"] if c] == ["왼쪽"]
    assert "right" not in g.reachable_from("left") and "end" in g.reachable_from("left")


def test_branch_conflict_only_on_same_path():
    g = parse_ink(INK)
    sc = lambda sid, chars: Scene(sid, 1, 1, 1.0, False, None, None, chars)
    scenes = [sc("s_left", ["k"]), sc("s_right", ["k"]), sc("s_end", ["k"])]
    node = {"s_left": "left", "s_right": "right", "s_end": "end"}
    facts = [Fact("f1", "k", "생사", "사망", False, "status", True, True, 1, "s_left", 1.0)]
    cs, ex = find_branch_conflicts(g, facts, scenes, node, {"k": "카일"})
    # 왼쪽 루트: 죽은 뒤 end 에 등장 → 모순 / 오른쪽 루트의 등장은 다른 루트라 제외
    assert [(c["type"], c["a"]["node"], c["b"]["node"], c["choices"]) for c in cs] == [("사망 후 등장", "left", "end", ["왼쪽"])]
    assert [(c["a"]["node"], c["b"]["node"]) for c in ex] == [("left", "right")]
