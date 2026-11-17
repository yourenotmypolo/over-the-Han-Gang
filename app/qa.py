"""기능 3: 그래프 기반 설정 질의응답 (GraphRAG Q&A)."""
from __future__ import annotations

from .llm import LLM
from .models import ANNOTATION_CATEGORIES, XAnswer, XQAEntities, norm_text
from .store import GraphStore

QA_SYSTEM = """너는 작가의 설정 비서다. 아래 [설정 사실]만 근거로 질문에 답한다.
- 사실 목록에 없는 내용은 추측하지 말고 "원고에서 확인되지 않습니다"라고 말한다.
- 답변 문장 안에 근거 사실 id를 [F3]처럼 붙이고, 회차를 함께 밝힌다.
- 시간에 따라 바뀐 설정이면 언제부터 언제까지인지 구분해서 답한다."""


def answer(question: str, store: GraphStore, llm: LLM) -> dict:
    ents = store.entities()
    names = {e.id: e.name for e in ents}
    qn = norm_text(question)
    # 1) 질문 속 엔티티 식별: 이름/별칭 문자열 일치 → 없으면 LLM
    hit = [e.id for e in ents if any(norm_text(n) and norm_text(n) in qn for n in e.all_names())]
    if not hit and ents:
        r = llm.structured(
            "질문이 가리키는 엔티티의 대표 이름을 목록에서 골라라. 없으면 빈 배열.",
            f"[엔티티 목록]\n" + "\n".join(f"- {e.name} ({', '.join(e.aliases)})" for e in ents) + f"\n\n[질문] {question}",
            XQAEntities, purpose="qa",
        )
        wanted = {norm_text(n) for n in r.entities}
        hit = [e.id for e in ents if norm_text(e.name) in wanted]

    # 2) 다중 홉 탐색: 질문 엔티티와 연결된 사실 + 이웃의 사실
    facts = store.subgraph(hit, hops=2) if hit else [f for f in store.facts() if f.category == "world_rule"]
    facts = [f for f in facts if f.predicate not in ("위치", "등장") or f.subject in hit]
    # 복선·비밀·앎 기록은 작가용 주석이라 설정 근거가 아니다(앎의 대상은 사실 id 라 그대로 보이면 혼란만 준다)
    facts = [f for f in facts if f.category not in ANNOTATION_CATEGORIES]
    facts.sort(key=lambda f: (f.valid_from, f.episode))
    facts = facts[:200]
    scenes = {s.id: s for s in store.scenes()}
    fid = {f"F{i + 1}": f for i, f in enumerate(facts)}

    def line(k, f):
        o = names.get(f.object, f.object) if f.object_is_entity else f.object
        s = scenes.get(f.scene_id)
        until = f" (→ {f.closed_at_episode}화에서 변경)" if f.closed_at_episode else ""
        return f"[{k}] {s.label if s else str(f.episode) + '화'}{until} | {names.get(f.subject, f.subject)} -{f.predicate}-> {o} | 원문: {f.evidence}"

    # 3) 근거 기반 답변 생성
    r = llm.structured(
        QA_SYSTEM,
        "[설정 사실]\n" + ("\n".join(line(k, f) for k, f in fid.items()) or "(없음)") + f"\n\n[질문] {question}",
        XAnswer, purpose="qa",
    )
    cites = []
    for k in r.cited_fact_ids:
        f = fid.get(k)
        if not f:
            continue
        s = scenes.get(f.scene_id)
        cites.append({"id": k, "fact_id": f.id, "episode": f.episode, "scene": s.label if s else "",
                      "evidence": f.evidence,
                      "triple": f"{names.get(f.subject, f.subject)} -{f.predicate}-> "
                                f"{names.get(f.object, f.object) if f.object_is_entity else f.object}"})
    return {"answer": r.answer, "citations": cites, "entities": [names[i] for i in hit]}
