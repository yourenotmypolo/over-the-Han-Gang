"""1차 규칙 기반 검사 (LLM 없이 그래프 데이터만으로 판정).

R1 단일값 속성 충돌 : 같은 시점에 값이 하나만 가능한 속성/관계가 다른 값으로 다시 나옴 (변화 서술 없음)
R2 사망 후 등장     : 이야기 내 시간상 사망 이후 장면에 직접 등장
R3 동시 위치 충돌   : 같은 시점(time_key)에 한 인물이 서로 다른 장소에 있음
"""
from __future__ import annotations

from typing import Iterable

from .models import Conflict, Fact, Scene, is_alive_value, is_dead_value, new_id, norm_predicate, norm_text


def signature(ctype: str, entity: str | None, existing_ids: Iterable[str], key: str) -> str:
    return f"{ctype}|{entity or ''}|{','.join(sorted(existing_ids))}|{norm_text(key)[:60]}"


def _same_value(a: str, b: str) -> bool:
    """표기만 다른 같은 값인지 ('검은색' = '검은' = '검은 머리')."""
    def core(s: str) -> str:
        s = norm_text(s)
        for suf in ("색", "빛", "머리", "눈동자", "눈"):
            if len(s) > len(suf) + 1 and s.endswith(suf):
                s = s[: -len(suf)]
        return s
    return core(a) == core(b)


def find_contradicting(f: Fact, existing: Iterable[Fact]) -> list[Fact]:
    """f 와 같은 주어·속성이고, f 의 시점에 유효하면서 값이 다른 단일값 사실."""
    if not f.single_valued or f.momentary or f.category == "world_rule":
        return []
    p = norm_predicate(f.predicate)
    out = []
    for g in existing:
        if g.id == f.id or g.subject != f.subject or not g.single_valued or g.momentary:
            continue
        if norm_predicate(g.predicate) != p:
            continue
        if _same_value(g.object, f.object):
            continue
        if g.valid_at(f.valid_from):
            out.append(g)
    return out


def r1_single_value(new_facts: list[Fact], existing: list[Fact], names: dict[str, str]) -> list[Conflict]:
    out = []
    for f in new_facts:
        if f.intended or f.is_change:
            continue
        olds = [g for g in find_contradicting(f, existing) if not g.intended]
        if not olds:
            continue
        g = olds[0]
        subj = names.get(f.subject, f.subject)
        obj_new = names.get(f.object, f.object)
        obj_old = names.get(g.object, g.object)
        out.append(Conflict(
            id=new_id("c"), type="단일값 속성 충돌", source="rule", severity="높음", entity=f.subject,
            new_fact_ids=[f.id], existing_fact_ids=[x.id for x in olds], new_evidence=f.evidence,
            explanation=f"{subj}의 '{f.predicate}'은(는) {g.episode}화에서 '{obj_old}'였는데, "
                        f"새 원고에서 '{obj_new}'(으)로 나옵니다. 그 사이에 바뀌었다는 서술이 없습니다.",
            signature=signature("단일값 속성 충돌", f.subject, [x.id for x in olds], f"{f.predicate}{obj_new}"),
        ))
    return out


def death_fact_at(entity_id: str, t: float, facts: Iterable[Fact]) -> Fact | None:
    """t 시점에 유효한 '사망' 사실 (그 이전에 사망한 경우)."""
    for g in facts:
        if g.subject != entity_id or g.intended:
            continue
        if norm_predicate(g.predicate) == "생사" and is_dead_value(g.object) and g.valid_from < t and g.valid_at(t):
            return g
    return None


def r2_dead_appearance(scene: Scene, appear_facts: dict[str, Fact], existing: list[Fact],
                       names: dict[str, str]) -> list[Conflict]:
    if scene.is_flashback:
        return []
    out = []
    for cid in scene.characters:
        d = death_fact_at(cid, scene.story_time, existing)
        if not d:
            continue
        af = appear_facts.get(cid)
        if af is not None and af.intended:
            continue
        name = names.get(cid, cid)
        out.append(Conflict(
            id=new_id("c"), type="사망 후 등장", source="rule", severity="높음", entity=cid,
            new_fact_ids=[af.id] if af else [], existing_fact_ids=[d.id],
            new_evidence=af.evidence if af else scene.text[:80],
            explanation=f"{name}은(는) {d.episode}화에서 사망했는데, 회상이 아닌 {scene.label} 장면에 직접 등장합니다.",
            signature=signature("사망 후 등장", cid, [d.id], scene.time_key or ""),
        ))
    return out


def r3_location(scene: Scene, appear_facts: dict[str, Fact], prev_scenes: list[Scene],
                existing: list[Fact], names: dict[str, str]) -> list[Conflict]:
    # time_key 는 이야기 내 특정 시점이므로 회상 장면이어도 비교한다
    if not scene.time_key or not scene.location:
        return []
    key = norm_text(scene.time_key)
    out = []
    for cid in scene.characters:
        for ps in prev_scenes:
            if ps.id == scene.id or not ps.time_key or not ps.location:
                continue
            if norm_text(ps.time_key) != key or ps.location == scene.location or cid not in ps.characters:
                continue
            old = next((g for g in existing if g.scene_id == ps.id and g.subject == cid
                        and norm_predicate(g.predicate) == "위치"), None)
            if old is not None and old.intended:
                continue
            af = appear_facts.get(cid)
            if af is not None and af.intended:
                continue
            name = names.get(cid, cid)
            out.append(Conflict(
                id=new_id("c"), type="동시 위치 충돌", source="rule", severity="중간", entity=cid,
                new_fact_ids=[af.id] if af else [], existing_fact_ids=[old.id] if old else [],
                new_evidence=af.evidence if af else "",
                explanation=f"'{scene.time_key}'에 {name}은(는) {ps.label}에서는 "
                            f"'{names.get(ps.location, ps.location)}'에 있었는데, 새 장면에서는 "
                            f"'{names.get(scene.location, scene.location)}'에 있습니다.",
                signature=signature("동시 위치 충돌", cid, [old.id] if old else [ps.id], scene.time_key),
            ))
            break
    return out
