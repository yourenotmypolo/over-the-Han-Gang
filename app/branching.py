"""기능 4: 분기 시나리오 경로 검증 (Ink 어댑터 + 도달 가능성 검사).

1) Ink 스크립트를 방향 그래프로 파싱한다. 노드 = knot 본문 / 선택지 본문 / gather, 간선 = 선택지·divert.
2) 노드마다 기능 1과 같은 추출 파이프라인으로 사실을 뽑는다 (같은 그래프·엔티티 병합 엔진 재사용).
3) 서로 충돌하는 두 사실이 '하나의 플레이 경로'에서 순서대로 도달 가능한 경우만 모순으로 보고하고,
   서로 다른 루트에만 있는 사실은 제외한다.

지원하는 Ink 문법(부분집합): === knot ===, = stitch, * / + 선택지([라벨] 포함), - gather, -> divert, -> END / DONE.
변수·조건식({x: ...}, ~ x = 1)은 해석하지 않는다(확장 계획).
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

from pydantic import BaseModel

from .adapters import RawScene
from .llm import LLM
from .models import Fact, Scene, is_dead_value, norm_predicate
from .pipeline import ingest_scene
from .rules import _same_value
from .store import MemoryStore

START = "(시작)"
KNOT_RE = re.compile(r"^\s*={2,}\s*(?:function\s+)?([\w.가-힣]+)\s*(?:\(.*\))?\s*=*\s*$")
STITCH_RE = re.compile(r"^\s*=\s*([\w가-힣]+)\s*$")
CHOICE_RE = re.compile(r"^\s*([*+])(?:\s*[*+])*\s*(.*)$")
GATHER_RE = re.compile(r"^\s*-(?!>)(?:\s*-(?!>))*\s*(?:\(\s*[\w가-힣]+\s*\))?\s*(.*)$")
DIVERT_RE = re.compile(r"->\s*([\w.가-힣]+)")
ENDS = {"END", "DONE"}


@dataclass
class Node:
    id: str
    knot: str
    choice: Optional[str] = None      # 이 노드로 들어오는 선택지 문구 (선택지 노드일 때)
    lines: list[str] = field(default_factory=list)
    edges: list[tuple[str, Optional[str]]] = field(default_factory=list)  # (대상 노드 id, 선택지 문구)

    @property
    def text(self) -> str:
        return "\n".join(x for x in self.lines if x).strip()


@dataclass
class BranchGraph:
    nodes: dict[str, Node]
    start: str

    def reachable_from(self, src: str) -> dict[str, list[tuple[str, str, Optional[str]]]]:
        """src 에서 갈 수 있는 모든 노드와 그 최단 경로 [(from, to, 선택지)]. src 자신은 포함하지 않는다(순환 제외)."""
        paths: dict[str, list] = {}
        q = deque([(src, [])])
        seen = {src}
        while q:
            cur, path = q.popleft()
            for to, label in self.nodes[cur].edges:
                if to in seen or to not in self.nodes:
                    continue
                seen.add(to)
                paths[to] = path + [(cur, to, label)]
                q.append((to, paths[to]))
        return paths


def parse_ink(text: str) -> BranchGraph:
    nodes: dict[str, Node] = {START: Node(START, START)}
    knot = START                  # 현재 knot(또는 knot.stitch) 이름
    container = nodes[START]      # 선택지가 매달리는 노드 (knot 본문 또는 gather)
    cur = container               # 지금 텍스트가 쌓이는 노드
    group: list[Node] = []        # 현재 선택지 묶음 (gather 에서 합류)
    counter = {"c": 0, "g": 0}

    def resolve(target: str) -> str:
        base = knot.split(".")[0]
        for cand in (target, f"{base}.{target}"):
            if cand in declared:
                return cand
        return target

    declared = set()
    for line in text.splitlines():
        m = KNOT_RE.match(line)
        if m:
            declared.add(m.group(1))
            base = m.group(1)
            continue
        m = STITCH_RE.match(line)
        if m and declared:
            declared.add(f"{base}.{m.group(1)}")

    def add_text(node: Node, s: str) -> None:
        targets = DIVERT_RE.findall(s)
        body = s.split("->")[0].strip()
        if body:
            node.lines.append(body)
        for t in targets:
            if t not in ENDS:
                node.edges.append((resolve(t), None))

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.split("//")[0].rstrip()
        s = line.strip()
        if not s or s.startswith(("~", "VAR ", "CONST ", "INCLUDE ", "#", "/*", "*/", "LIST ")):
            continue
        m = KNOT_RE.match(line)
        if m:
            knot = m.group(1)
            container = cur = nodes.setdefault(knot, Node(knot, knot))
            group = []
            continue
        m = STITCH_RE.match(line)
        if m:
            knot = f"{knot.split('.')[0]}.{m.group(1)}"
            container = cur = nodes.setdefault(knot, Node(knot, knot))
            group = []
            continue
        m = CHOICE_RE.match(line)
        if m:
            rest = m.group(2)
            b = re.match(r"^(.*?)\[(.*?)\](.*)$", rest)
            if b:
                label, body = (b.group(1) + b.group(2)).strip(), (b.group(1) + b.group(3)).strip()
            else:
                label, body = rest.split("->")[0].strip(), rest
            counter["c"] += 1
            cur = Node(f"{knot}#선택{counter['c']}", knot, choice=label or "(선택)")
            nodes[cur.id] = cur
            container.edges.append((cur.id, cur.choice))
            group.append(cur)
            add_text(cur, body)
            continue
        m = GATHER_RE.match(line)
        if m and group:
            counter["g"] += 1
            g = Node(f"{knot}#합류{counter['g']}", knot)
            nodes[g.id] = g
            for c in group:
                if not c.edges:
                    c.edges.append((g.id, None))
            container = cur = g
            group = []
            add_text(g, m.group(1))
            continue
        add_text(cur, s)

    first = nodes[START]
    if first.text or first.edges:
        start = START
    else:
        del nodes[START]
        start = next(iter(nodes), START)
    return BranchGraph(nodes, start)


# ---------------------------------------------------------------------------
# 도달 가능성 기반 충돌 검사 (LLM 없이 판정)
# ---------------------------------------------------------------------------

def find_branch_conflicts(g: BranchGraph, facts: list[Fact], scenes: list[Scene], scene_node: dict[str, str],
                          names: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """(실제 플레이 경로에서 만나는 충돌, 서로 다른 루트라 제외한 충돌)"""
    reach = {nid: g.reachable_from(nid) for nid in g.nodes}
    from_start = {g.start: [], **reach[g.start]}
    conflicts, excluded, seen = [], [], set()

    def triple(f: Fact) -> str:
        o = names.get(f.object, f.object) if f.object_is_entity else f.object
        return f"{names.get(f.subject, f.subject)} -{f.predicate}-> {o}"

    def side(node: str, f: Optional[Fact], evidence: str = "") -> dict:
        return {"node": node, "triple": triple(f) if f else "", "evidence": f.evidence if f else evidence}

    def report(ctype: str, entity: str, a: str, b: str, fa: Fact, fb: Optional[Fact], b_evidence: str = "") -> None:
        key = (ctype, entity, a, b)
        if key in seen or a not in from_start:
            return
        seen.add(key)
        path = from_start[a] + reach[a][b]
        conflicts.append({
            "type": ctype, "entity": names.get(entity, entity), "a": side(a, fa), "b": side(b, fb, b_evidence),
            "path": [{"from": x, "to": y, "choice": c} for x, y, c in path],
            "choices": [c for _, _, c in path if c],
        })

    def exclude(ctype: str, entity: str, a: str, b: str, fa: Fact, fb: Optional[Fact], b_evidence: str = "") -> None:
        key = (ctype, entity, *sorted((a, b)))
        if key in seen:
            return
        seen.add(key)
        excluded.append({"type": ctype, "entity": names.get(entity, entity), "a": side(a, fa), "b": side(b, fb, b_evidence),
                         "reason": f"'{a}'와(과) '{b}'는 한 번의 플레이에서 함께 지나갈 수 없는 서로 다른 루트입니다."})

    node_of = lambda f: scene_node.get(f.scene_id)

    # 사망 후 등장: A 에서 죽은 인물이, A 를 지난 뒤 도달하는 B 에 직접 등장
    for d in facts:
        if norm_predicate(d.predicate) != "생사" or not is_dead_value(d.object):
            continue
        a = node_of(d)
        for sc in scenes:
            b = scene_node.get(sc.id)
            if not a or not b or a == b or sc.is_flashback or d.subject not in sc.characters:
                continue
            ev = next((f.evidence for f in facts if f.scene_id == sc.id and f.subject == d.subject
                       and norm_predicate(f.predicate) in ("위치", "등장")), "")
            if b in reach[a]:
                report("사망 후 등장", d.subject, a, b, d, None, ev)
            elif a not in reach[b]:
                exclude("사망 후 등장", d.subject, a, b, d, None, ev)

    # 단일값 속성 충돌: 같은 주어·속성의 값이 다르고, 뒤에 오는 쪽에 변화 서술이 없음
    cand = [f for f in facts if f.single_valued and not f.momentary and f.category != "world_rule" and node_of(f)]
    for i, f in enumerate(cand):
        for h in cand[i + 1:]:
            a, b = node_of(f), node_of(h)
            if a == b or f.subject != h.subject or norm_predicate(f.predicate) != norm_predicate(h.predicate):
                continue
            if _same_value(f.object, h.object):
                continue
            if norm_predicate(f.predicate) == "생사" and (("사망 후 등장", f.subject, a, b) in seen
                                                       or ("사망 후 등장", f.subject, b, a) in seen):
                continue
            if b in reach[a] and not h.is_change:
                report("단일값 속성 충돌", f.subject, a, b, f, h)
            elif a in reach[b] and not f.is_change:
                report("단일값 속성 충돌", f.subject, b, a, h, f)
            elif b not in reach[a] and a not in reach[b]:
                exclude("단일값 속성 충돌", f.subject, a, b, f, h)
    return conflicts, excluded


# ---------------------------------------------------------------------------
# 상위 흐름
# ---------------------------------------------------------------------------

class XBranchNote(BaseModel):
    index: int
    explanation: str
    suggestion: str


class XBranchNotes(BaseModel):
    notes: list[XBranchNote]


EXPLAIN_SYSTEM = """너는 분기형 게임 시나리오 검수자다. 각 항목은 한 번의 플레이에서 실제로 만나게 되는 설정 충돌이다.
항목마다 (1) 플레이어가 그 선택지 순서를 따랐을 때 화면에서 어떤 어색한 상황을 보게 되는지 한두 문장으로 설명하고(explanation),
(2) 분기 조건 추가나 대사 수정 같은 구체적인 수정 방향을 한 문장으로 제안한다(suggestion). index 는 항목 번호를 그대로 쓴다."""


def verify(text: str, llm: LLM, progress: Callable[[str, float], None] = lambda m, p: None) -> dict:
    t0 = time.time()
    g = parse_ink(text)
    order = [g.start, *g.reachable_from(g.start)] if g.start in g.nodes else []
    unreachable = [nid for nid in g.nodes if nid not in order]
    store = MemoryStore(persist=False)
    scene_node: dict[str, str] = {}
    todo = [nid for nid in order if g.nodes[nid].text]
    for i, nid in enumerate(todo, 1):
        progress(f"{nid} 추출 중", (i - 1) / max(1, len(todo)))
        ir = ingest_scene(RawScene(1, i, nid, g.nodes[nid].text), store, llm)
        scene_node[ir.scene.id] = nid

    names = {e.id: e.name for e in store.entities()}
    conflicts, excluded = find_branch_conflicts(g, store.facts(), store.scenes(), scene_node, names)

    if conflicts:
        progress("충돌 상황 설명 생성 중", 0.95)
        lines = []
        for i, c in enumerate(conflicts):
            lines.append(f"[{i}] {c['type']} / {c['entity']}\n  선택지 순서: {' → '.join(c['choices']) or '(선택 없음)'}\n"
                         f"  먼저({c['a']['node']}): {c['a']['triple']} | {c['a']['evidence']}\n"
                         f"  나중({c['b']['node']}): {c['b']['triple']} | {c['b']['evidence']}")
        try:
            notes = llm.structured(EXPLAIN_SYSTEM, "\n".join(lines), XBranchNotes, purpose="branch_explain")
            for n in notes.notes:
                if 0 <= n.index < len(conflicts):
                    conflicts[n.index].update(explanation=n.explanation, suggestion=n.suggestion)
        except Exception:
            pass
    for c in conflicts:
        c.setdefault("explanation", f"'{c['a']['node']}'을(를) 지난 뒤 '{c['b']['node']}'에 도달하면 설정이 충돌합니다.")
        c.setdefault("suggestion", "")

    progress("완료", 1.0)
    return {
        "nodes": [{"id": n.id, "knot": n.knot, "choice": n.choice, "text": n.text[:120]} for n in g.nodes.values()],
        "edges": [{"from": n.id, "to": to, "choice": label} for n in g.nodes.values() for to, label in n.edges],
        "start": g.start, "unreachable": unreachable,
        "conflicts": conflicts, "excluded": excluded, "seconds": round(time.time() - t0, 1),
    }
