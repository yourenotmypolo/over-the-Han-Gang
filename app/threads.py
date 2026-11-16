"""기능 A: 복선 장부.

장면마다 LLM 이 (1) 새로 심긴 복선 (2) 이 장면에서 회수된 복선 (3) 다시 언급만 된 복선을 고른다.
복선은 category="thread" 인 Fact 로 저장한다. 열린 복선 = valid_to 가 없는 thread 사실이고,
회수되면 기존 시간축 그래프처럼 유효 기간을 닫는다(valid_to, closed_at_episode).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .adapters import RawScene
from .models import Fact, Scene, new_id, norm_text
from .store import GraphStore

EPS = 0.001


class XNewThread(BaseModel):
    title: str = Field(description="복선을 한 줄로 부르는 이름 (예: 검은 편지의 발신인)")
    kind: Literal["수수께끼", "약속", "물건", "예고", "기타"]
    subject: str = Field(description="이 복선과 가장 관련된 인물·사물·장소. 주어진 이름 목록에서 고른다")
    evidence: str = Field(description="복선이 심긴 원문 구절 (원문 그대로, 40자 이내)")


class XThreadRef(BaseModel):
    thread_id: str = Field(description="열린 복선 목록의 번호 (예: T3)")
    evidence: str = Field(description="회수된 원문 구절 (원문 그대로, 40자 이내)")


class XThreadScan(BaseModel):
    new_threads: list[XNewThread]
    resolved: list[XThreadRef]
    mentioned: list[str] = Field(description="이 장면에서 다시 언급만 된 열린 복선 번호 (예: T1)")


THREAD_SYSTEM = """너는 연재 소설의 복선을 관리하는 편집자다. 장면 하나를 읽고 복선 장부를 갱신한다.

- 복선은 "독자가 나중에 답을 기대하게 되는 것"만이다: 밝혀지지 않은 정체·이유(수수께끼), 인물이 한 약속(약속),
  의미심장하게 등장했지만 쓰임이 나오지 않은 물건(물건), 예언·경고(예고).
- 그 장면 안에서 바로 풀리는 것, 단순한 배경 묘사, 이미 목록에 있는 복선은 new_threads 에 넣지 않는다.
- resolved 는 목록의 복선이 이 장면에서 실제로 답을 얻었을 때만. 다시 언급되기만 했으면 mentioned 에 넣는다.
- subject 는 주어진 이름 목록에서 고른다. evidence 는 원문 그대로 40자 이내.
- 확신이 없으면 넣지 않는다. 없으면 빈 배열."""


@dataclass
class ThreadDelta:
    opened: list[Fact] = field(default_factory=list)
    resolved: list[Fact] = field(default_factory=list)
    mentioned: list[Fact] = field(default_factory=list)


def open_threads(store: GraphStore) -> list[Fact]:
    ts = [f for f in store.facts() if f.category == "thread" and f.valid_to is None and not f.intended]
    return sorted(ts, key=lambda f: (f.valid_from, f.id))


def find_entity(name: str, store: GraphStore) -> Optional[str]:
    key = norm_text(name)
    if not key:
        return None
    for e in store.entities():
        if any(norm_text(n) == key for n in e.all_names()):
            return e.id
    return None


def resolve_entity(name: str, scene: Scene, store: GraphStore) -> Optional[str]:
    """복선·비밀을 매달 엔티티. 이름으로 못 찾으면 그 장면의 첫 등장인물, 그다음 장소."""
    eid = find_entity(name, store)
    if eid:
        return eid
    if scene.characters:
        return scene.characters[0]
    return scene.location


def scan_scene(raw: RawScene, scene: Scene, store: GraphStore, llm) -> ThreadDelta:
    opened = open_threads(store)
    ids = {f"T{i + 1}": f for i, f in enumerate(opened)}
    names = [e.name for e in store.entities()]
    present = [n.name for n in (store.get_entity(c) for c in scene.characters) if n]
    user = (
        f"[열린 복선]\n" + ("\n".join(f"{k} | {f.predicate} | {f.object} | {f.episode}화에 심김" for k, f in ids.items()) or "(없음)")
        + f"\n\n[이름 목록] {', '.join(names) or '(없음)'}\n[이 장면의 등장인물] {', '.join(present) or '(없음)'}"
        + f"\n\n[장면] {raw.episode}화 #{raw.scene_no}{' (회상)' if scene.is_flashback else ''}\n{raw.text}"
    )
    scan: XThreadScan = llm.structured(THREAD_SYSTEM, user, XThreadScan, purpose="threads")

    delta = ThreadDelta()
    # 회상 장면에서는 새 복선을 심지 않는다(과거를 다시 보여 줄 뿐)
    if not scene.is_flashback:
        titles = {norm_text(f.object) for f in opened}
        for x in scan.new_threads:
            key = norm_text(x.title)
            subj = resolve_entity(x.subject, scene, store)
            if not key or key in titles or not subj:
                continue
            titles.add(key)
            f = Fact(new_id("f"), subj, x.kind, x.title.strip(), False, "thread", False, False,
                     raw.episode, scene.id, scene.story_time, evidence=x.evidence, last_episode=raw.episode)
            store.add_fact(f)
            delta.opened.append(f)

    done = set()
    for r in scan.resolved:
        f = ids.get(r.thread_id.strip())
        if f is None or f.id in done:
            continue
        done.add(f.id)
        f.valid_to = max(scene.story_time, f.valid_from + EPS)
        f.closed_at_episode = raw.episode
        f.closing_evidence = r.evidence
        f.last_episode = raw.episode
        store.update_fact(f)
        delta.resolved.append(f)

    for tid in scan.mentioned:
        f = ids.get(tid.strip())
        if f is None or f.id in done:
            continue
        done.add(f.id)
        f.last_episode = max(f.last_episode or f.episode, raw.episode)
        store.update_fact(f)
        delta.mentioned.append(f)
    return delta


def ledger(store: GraphStore, dormant_after: int) -> dict:
    scenes = store.scenes()
    current = max((s.episode for s in scenes), default=0)
    labels = {s.id: s.label for s in scenes}
    names = {e.id: e.name for e in store.entities()}
    rows = []
    for f in store.facts():
        if f.category != "thread" or f.intended:
            continue
        status = "open" if f.valid_to is None else "resolved"
        dormant_for = current - (f.last_episode or f.episode) if status == "open" else 0
        rows.append({
            "id": f.id, "kind": f.predicate, "title": f.object, "entity": f.subject,
            "entity_name": names.get(f.subject, ""), "opened_episode": f.episode,
            "opened_scene": labels.get(f.scene_id, f"{f.episode}화"), "evidence": f.evidence,
            "status": status, "resolved_episode": f.closed_at_episode, "closing_evidence": f.closing_evidence,
            "last_episode": f.last_episode or f.episode, "dormant_for": dormant_for,
            "is_dormant": status == "open" and dormant_for >= dormant_after,
        })
    # 잠든 것(오래된 순) → 열린 것 → 회수된 것(최근 순)
    rows.sort(key=lambda r: (0, -r["dormant_for"]) if r["is_dormant"] else
              (1, r["opened_episode"]) if r["status"] == "open" else (2, -(r["resolved_episode"] or 0)))
    return {"current_episode": current, "threads": rows}
