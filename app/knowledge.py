"""기능 B: 인물별 앎 추적.

본문이 '숨겨져 있다'고 밝힌 비밀(category="secret")과, 그 비밀을 누가 언제 알게 됐는지(category="knowledge")를
시간축 사실로 저장한다. 인물이 아직 알 수 없는 비밀을 아는 것처럼 말하거나 행동하면 '앎의 모순'이다.
판정은 규칙(그 시점에 아는 사람인가)이고, LLM 은 장면에서 비밀·알게 됨·사용을 고르는 일만 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from .adapters import RawScene
from .models import Conflict, Fact, Scene, new_id, norm_text
from .rules import signature
from .store import GraphStore
from .threads import find_entity, resolve_entity


class XNewSecret(BaseModel):
    statement: str = Field(description="비밀의 내용 한 문장 (예: 미라는 적국의 첩자다)")
    about: str = Field(description="비밀의 대상 인물·사물 (이름 목록에서)")
    known_by: list[str] = Field(description="본문이 이 비밀을 안다고 밝힌 인물 (이름 목록에서)")
    evidence: str = Field(description="비밀임이 드러난 원문 구절 (원문 그대로, 40자 이내)")


class XKnowledgeEvent(BaseModel):
    secret_id: str = Field(description="알려진 비밀 목록의 번호 (예: K2)")
    character: str = Field(description="인물 이름 (이름 목록에서)")
    evidence: str = Field(description="원문 구절 (원문 그대로, 40자 이내)")
    certain: bool = Field(description="본문으로 분명하면 true. 짐작·의심·우연한 일치면 false")


class XKnowledgeScan(BaseModel):
    new_secrets: list[XNewSecret]
    learns: list[XKnowledgeEvent] = Field(description="이 장면에서 비밀을 알게 된 인물")
    uses: list[XKnowledgeEvent] = Field(description="이 장면에서 비밀을 알아야만 할 수 있는 말·행동을 한 인물")


# 본문이 숨김을 밝혀야 비밀로 인정한다(LLM 이 '레아는 공주다' 같은 공개 정보를 비밀로 올리는 것을 막는다)
SECRECY_CUES = re.compile(r"몰래|비밀|숨기|숨긴|숨겨|감추|감춘|모르게|아무도 모르|알지 못|만 아|만이 알|만 알|아무에게도 말하지")

KNOWLEDGE_SYSTEM = """너는 연재 소설에서 인물마다 무엇을 알고 있는지 추적하는 편집자다. 장면 하나를 읽고 기록한다.

- 비밀은 본문이 "숨겨져 있다"거나 "특정 인물만 안다"고 밝힌 정보만이다. 모두가 아는 사실, 독자만 아는 서술은 넣지 않는다.
  신분·직업·관계처럼 공개된 정보는 비밀이 아니다.
- 이미 목록에 있는 비밀과 같은 내용이면 new_secrets 에 다시 넣지 말고, 그 번호로 learns·uses 에 쓴다.
- known_by 에는 본문이 그 정보를 안다고 밝힌 인물만 넣는다. 그 장면에 함께 있었다는 이유만으로 넣지 않는다.
- learns 는 인물이 그 비밀을 이 장면에서 목격하거나 전해 들어 알게 되었을 때.
- uses 는 그 비밀을 알아야만 할 수 있는 말이나 행동을 했을 때만: 비밀을 직접 입에 올림, 그것을 근거로 추궁·협박·폭로함, 그것에 맞춰 대비함.
  본문이 분명하면 certain=true. 짐작, 의심, 우연한 일치는 certain=false.
- 이 장면에서 처음 고백을 듣거나 목격해 알게 된 인물은 uses 가 아니라 learns 에 넣는다.
- 확신이 없으면 넣지 않는다. 없으면 빈 배열."""


@dataclass
class KnowledgeDelta:
    new_secrets: list[Fact] = field(default_factory=list)
    learned: list[Fact] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)


def secrets(store: GraphStore) -> list[Fact]:
    ss = [f for f in store.facts() if f.category == "secret" and not f.intended]
    return sorted(ss, key=lambda f: (f.valid_from, f.id))


def knowers(secret_id: str, store: GraphStore, at: float) -> set[str]:
    return {f.subject for f in store.facts()
            if f.category == "knowledge" and f.object == secret_id and f.valid_from <= at}


def _knows(person: str, secret: Fact, raw: RawScene, scene: Scene, evidence: str) -> Fact:
    return Fact(new_id("f"), person, "앎", secret.id, False, "knowledge", False, False,
                raw.episode, scene.id, scene.story_time, evidence=evidence)


def scan_scene(raw: RawScene, scene: Scene, store: GraphStore, llm) -> KnowledgeDelta:
    known = secrets(store)
    ids = {f"K{i + 1}": f for i, f in enumerate(known)}
    names = {e.id: e.name for e in store.entities()}
    listing = "\n".join(f"{k} | {f.object} | 아는 인물: {', '.join(names.get(p, p) for p in knowers(f.id, store, scene.story_time)) or '없음'}"
                        for k, f in ids.items())
    present = [names.get(c, c) for c in scene.characters]
    user = (f"[알려진 비밀]\n{listing or '(없음)'}\n\n[이름 목록] {', '.join(names.values()) or '(없음)'}\n"
            f"[이 장면의 등장인물] {', '.join(present) or '(없음)'}\n\n"
            f"[장면] {raw.episode}화 #{raw.scene_no}{' (회상)' if scene.is_flashback else ''}\n{raw.text}")
    scan: XKnowledgeScan = llm.structured(KNOWLEDGE_SYSTEM, user, XKnowledgeScan, purpose="knowledge")

    delta = KnowledgeDelta()
    statements = {norm_text(f.object) for f in known}
    for x in scan.new_secrets:
        about = resolve_entity(x.about, scene, store)
        key = norm_text(x.statement)
        if not about or not key or key in statements or not SECRECY_CUES.search(f"{x.evidence} {raw.text}"):
            continue
        statements.add(key)
        s = Fact(new_id("f"), about, "비밀", x.statement.strip(), False, "secret", False, False,
                 raw.episode, scene.id, scene.story_time, evidence=x.evidence)
        store.add_fact(s)
        delta.new_secrets.append(s)
        ids[f"K{len(ids) + 1}"] = s
        # 인물 이름은 이름으로만 찾는다: 다른 인물로 대신 채우면 엉뚱한 사람의 모순이 된다
        for who in {p for p in (find_entity(n, store) for n in x.known_by) if p}:
            k = _knows(who, s, raw, scene, x.evidence)
            store.add_fact(k)
            delta.learned.append(k)

    for x in scan.learns:
        s, who = ids.get(x.secret_id.strip()), find_entity(x.character, store)
        if s is None or who is None or who in knowers(s.id, store, scene.story_time):
            continue
        k = _knows(who, s, raw, scene, x.evidence)
        store.add_fact(k)
        delta.learned.append(k)

    if scene.is_flashback:
        return delta  # 회상 속 인물은 그때 알던 것을 말한다고 볼 수 없어 판정하지 않는다
    intended = store.intended_signatures()
    for x in scan.uses:
        s, who = ids.get(x.secret_id.strip()), find_entity(x.character, store)
        if not x.certain or s is None or who is None or s.intended or who in knowers(s.id, store, scene.story_time):
            continue
        name = names.get(who, x.character)
        later = sorted(f.episode for f in store.facts()
                       if f.category == "knowledge" and f.object == s.id and f.subject == who)
        explanation = (f"{name}은(는) '{s.object}'을(를) {later[0]}화에서야 알게 됩니다. 이 장면은 그보다 앞인데 이미 아는 것처럼 말합니다."
                       if later else f"{name}이(가) '{s.object}'을(를) 알게 된 장면이 없습니다. 그런데 이 장면에서 아는 것처럼 말합니다.")
        # 인물+비밀로만 키를 만든다: LLM 이 고르는 인용문은 실행마다 달라져 '의도됨' 표시가 풀린다
        sig = signature("앎의 모순", who, [s.id], "")
        if sig in intended:
            continue
        delta.conflicts.append(Conflict(new_id("c"), "앎의 모순", "rule", "중간", who, [], [s.id], x.evidence,
                                        explanation, signature=sig))
    return delta
