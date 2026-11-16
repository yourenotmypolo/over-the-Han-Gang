"""기능 C: 만약에 영향 분석.

"카일이 3화에서 죽었다면?" 같은 질문을 가정한 사실 하나로 바꾸고(LLM), 그 사실을 이미 쓴 원고의
나중 장면들에 규칙으로 대 본다(결정적). 그래프는 바꾸지 않는다.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from .models import (ANNOTATION_CATEGORIES, MOMENTARY_CATEGORIES, Fact, is_dead_value, norm_predicate)
from .rules import _same_value
from .store import GraphStore
from .threads import find_entity

MAX_IMPACTS = 60
STANDARD_PREDICATES = ["생사", "거주지", "직위", "소속", "나이", "눈색", "머리색"]


class XWhatIf(BaseModel):
    understood: bool = Field(description="질문을 '어떤 인물·대상의 어떤 설정이 몇 화부터 어떤 값이 된다'로 바꿀 수 있으면 true")
    subject: str = Field(description="바뀌는 인물·대상의 이름 (이름 목록에서)")
    predicate: str = Field(description="바뀌는 설정. 표준 이름이 있으면 그것을 쓴다")
    object: str = Field(description="새 값. 죽음이면 '사망'")
    object_is_entity: bool = Field(description="새 값이 이름 목록의 인물·장소·집단이면 true")
    at_episode: int = Field(description="바뀌는 회차")
    at_scene: Optional[int] = Field(description="그 회차의 몇 번째 장면인지. 질문에 없으면 null")
    restated: str = Field(description="가정을 한 문장으로 다시 쓴 것")


class XImpactNote(BaseModel):
    index: int
    breaks: bool = Field(description="가정이 사실이면 이 장면·설정이 그대로는 성립하지 않으면 true")
    explanation: str = Field(description="왜 깨지는지(또는 왜 괜찮은지) 한 문장")


class XImpactNotes(BaseModel):
    notes: list[XImpactNote]
    summary: str = Field(description="작가에게 전하는 영향 요약 두 문장 이내")


WHATIF_SYSTEM = """너는 연재 소설의 설정 편집자다. 작가의 '만약에' 질문을 가정한 설정 변경 하나로 바꾼다.
- 죽음은 predicate '생사', object '사망'. 이사는 '거주지', 승진·강등은 '직위'처럼 표준 이름을 쓴다.
- subject 는 반드시 주어진 이름 목록에서 고른다. 목록에 없거나 회차를 알 수 없으면 understood=false."""

IMPACT_SYSTEM = """너는 연재 소설의 설정 편집자다. 가정한 설정 변경과, 그 뒤에 이미 쓰인 장면·설정 목록을 받는다.
각 항목이 가정 아래에서도 그대로 성립하는지 판단하고 한 문장으로 설명한다. 마지막에 작가에게 전할 요약을 쓴다.
index 는 항목 번호를 그대로 쓴다."""


def hypothetical_fact(w: XWhatIf, store: GraphStore) -> Optional[Fact]:
    subj = find_entity(w.subject, store)
    if not subj:
        return None
    obj, is_ent = w.object.strip(), False
    if w.object_is_entity:
        oid = find_entity(w.object, store)
        if oid:
            obj, is_ent = oid, True
    cat = "status" if norm_predicate(w.predicate) == "생사" else "attribute"
    return Fact("whatif", subj, w.predicate.strip(), obj, is_ent, cat, True, True,
                w.at_episode, "whatif", w.at_episode + (w.at_scene or 0) / 100)


def find_impacts(h: Fact, store: GraphStore) -> list[dict]:
    scenes = {s.id: s for s in store.scenes()}
    facts = store.facts()
    p = norm_predicate(h.predicate)
    dies = p == "생사" and is_dead_value(h.object)
    out = []

    def item(kind, f: Optional[Fact], scene, reason, breaks):
        s = scene or scenes.get(f.scene_id) if f else scene
        return {"kind": kind, "fact_id": f.id if f else None, "scene_id": s.id if s else None,
                "scene_label": s.label if s else f"{f.episode}화", "episode": s.episode if s else f.episode,
                "story_time": s.story_time if s else f.valid_from,
                "evidence": (f.evidence if f and f.evidence else (s.text[:80] if s else "")),
                "reason": reason, "breaks": breaks}

    if dies:
        for s in scenes.values():
            if s.story_time <= h.valid_from or s.is_flashback or h.subject not in s.characters:
                continue
            appear = next((f for f in facts if f.scene_id == s.id and f.subject == h.subject
                           and norm_predicate(f.predicate) in ("위치", "등장")), None)
            out.append(item("사망 후 등장", appear, s, f"{h.episode}화에서 죽었다면 {s.label} 장면에 직접 등장할 수 없습니다.", True))

    for f in facts:
        if f.valid_from <= h.valid_from or f.category in ANNOTATION_CATEGORIES:
            continue
        same = f.subject == h.subject and norm_predicate(f.predicate) == p
        if same and f.single_valued and not f.momentary and not f.is_change and not _same_value(f.object, h.object):
            out.append(item("값 충돌", f, None, f"이 장면은 '{f.predicate}'을(를) 가정과 다른 값으로 적고 있고, 그 사이에 바뀌었다는 서술이 없습니다.", True))
        elif (dies and (f.subject == h.subject or (f.object_is_entity and f.object == h.subject))
              and f.category not in MOMENTARY_CATEGORIES and f.category != "world_rule" and norm_predicate(f.predicate) != "생사"):
            out.append(item("관련 설정", f, None, "죽은 뒤에 생긴 설정입니다. 다시 확인이 필요합니다.", False))

    out.sort(key=lambda x: (x["story_time"], x["kind"] != "사망 후 등장"))
    return out[:MAX_IMPACTS]


def analyze(question: str, store: GraphStore, llm) -> dict:
    scenes = store.scenes()
    if not scenes:
        return {"ok": False, "message": "먼저 설정 구축에서 그래프를 만들어 주세요."}
    ents = store.entities()
    user = (f"[질문] {question}\n[이름 목록] {', '.join(e.name for e in ents)}\n"
            f"[표준 설정 이름] {', '.join(STANDARD_PREDICATES)}\n[마지막 회차] {max(s.episode for s in scenes)}화")
    w: XWhatIf = llm.structured(WHATIF_SYSTEM, user, XWhatIf, purpose="whatif_parse")
    h = hypothetical_fact(w, store) if w.understood else None
    if h is None:
        return {"ok": False, "message": "질문을 그래프의 인물·설정과 연결하지 못했습니다. 인물 이름과 회차를 넣어 다시 물어 주세요."}

    impacts = find_impacts(h, store)
    names = {e.id: e.name for e in ents}
    summary = ""
    for i in impacts:
        i["explanation"] = i["reason"]
    if impacts:
        lines = [f"[{k}] {x['kind']} | {x['scene_label']} | {x['evidence']}" for k, x in enumerate(impacts)]
        try:
            notes: XImpactNotes = llm.structured(IMPACT_SYSTEM, f"[가정] {w.restated}\n\n[항목]\n" + "\n".join(lines),
                                                 XImpactNotes, purpose="whatif_explain")
            summary = notes.summary
            for n in notes.notes:
                if 0 <= n.index < len(impacts):
                    x = impacts[n.index]
                    x["explanation"] = n.explanation or x["reason"]
                    if x["kind"] == "관련 설정":
                        x["breaks"] = n.breaks
        except Exception:
            pass  # 설명이 실패해도 규칙이 찾은 영향은 그대로 보여 준다

    by_ep: dict[str, int] = {}
    for x in impacts:
        if x["breaks"]:
            by_ep[str(x["episode"])] = by_ep.get(str(x["episode"]), 0) + 1
    obj = names.get(h.object, h.object) if h.object_is_entity else h.object
    return {
        "ok": True,
        "change": {"subject_name": names.get(h.subject, w.subject), "predicate": h.predicate, "object": obj,
                   "at": f"{w.at_episode}화" + (f" #{w.at_scene}" if w.at_scene else ""), "restated": w.restated},
        "impacts": impacts, "by_episode": by_ep, "summary": summary,
        "fact_ids": [x["fact_id"] for x in impacts if x["fact_id"]], "entity": h.subject,
    }
