"""기능 1(설정 추출·그래프 구축)과 기능 2(하이브리드 모순 탐지)의 핵심 흐름."""
from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import config, knowledge, threads
from .adapters import RawScene, parse
from .llm import LLM
from .models import (ANNOTATION_CATEGORIES, Conflict, Entity, Extraction, Fact, Scene, XEntity, XJudgement, XMergeDecision,
                     is_dead_value, new_id, norm_predicate, norm_text)
from .overlay import OverlayStore
from .rules import find_contradicting, r1_single_value, r2_dead_appearance, r3_location, signature
from .store import GraphStore

log = logging.getLogger(__name__)
RULE_TYPES = {"단일값 속성 충돌", "사망 후 등장", "동시 위치 충돌"}
EPS = 0.001

# ---------------------------------------------------------------------------
# 프롬프트
# ---------------------------------------------------------------------------

EXTRACT_SYSTEM = """너는 소설·드라마 대본·게임 시나리오 원고에서 '설정'을 추출하는 도구다.
주어진 장면 하나에서 엔티티(인물, 장소, 사물, 집단, 개념)와 사실을 추출해 스키마에 맞게 출력한다.

[엔티티]
- 기존 엔티티 목록에 같은 대상이 있으면 반드시 그 대표 이름을 name 으로 쓴다.
- 이 장면에서 쓰인 다른 호칭·별명·직함("김 대리", "그 남자", "단장님")은 aliases 에 넣는다.
- 대명사로만 지칭된 대상은 문맥상 확실할 때만 연결한다.

[사실] (subject, predicate, object) = "subject 의 predicate 는 object 이다"
예) (레아, 스승, 카일) = 레아의 스승은 카일
표준 predicate (해당되면 반드시 이 이름을 쓴다):
- 생사: object 는 "사망" 또는 "생존". category=status, single_valued=true. 죽음이 서술되면 반드시 생사=사망, is_change=true
- 나이, 성별, 눈색, 머리색, 출신지 : category=attribute, single_valued=true
- 직업, 직위, 소속, 거주지 : category=status, single_valued=true
- 아버지, 어머니, 배우자 : category=relation, single_valued=true, object_is_entity=true
- 형제, 자매, 자녀, 친구, 연인, 스승, 제자, 적, 주군, 부하 : category=relation, single_valued=false
- 능력:<무엇> (예: 능력:수영, 능력:마법) : object 는 "가능" 또는 "불가능". category=attribute, single_valued=true
- 성격 : category=attribute, single_valued=false
- 규칙 : 이야기 세계의 법칙. subject 는 관련 개념(예: 마법, 왕국법), object 는 규칙 문장. category=world_rule
- 그 밖의 중요한 행동·사건은 predicate 를 짧은 동사구(예: 검술을 배움, 배신함)로, category=event
- '위치'는 추출하지 않는다(장면 정보로 시스템이 만든다).

규칙:
- 본문에 쓰인 내용만 추출하고 추측하지 않는다. 이미 알려진 사실이 다시 나와도 추출한다.
- is_change 는 본문이 '바뀌었다'고 서술할 때만 true (이사했다, 열여덟이 되었다, 기사로 승진했다, 죽었다).
  단순히 이전과 다른 값이 쓰였다는 이유로 true 로 하지 않는다.
- 대사로 말한 내용도 추출하되 evidence 에 대사를 그대로 넣는다.
- evidence 는 원문 그대로, 40자 이내로.

[장면 정보]
- is_flashback: 회상·과거 장면이면 true. 이전 회차 사건을 다시 보여주면 flashback_to_episode 에 그 회차.
- time_key: 이야기 내 시점이 명시적으로 특정될 때만(예: "건국제 첫날 밤"). 기존 time_key 와 같은 시점이면 같은 문자열을 재사용. 불명확하면 null.
- characters_present: 이 장면에 직접 등장해 행동하거나 말하는 인물만. 언급되거나 회상 속에만 나오는 인물은 제외."""

MERGE_SYSTEM = """너는 소설 설정 데이터의 엔티티 병합 판정기다.
새로 등장한 표현이 기존 엔티티와 같은 대상인지, 장면 문맥과 설명을 근거로 판단한다. 확실하지 않으면 false."""

JUDGE_SYSTEM = """너는 연재물 설정 검수 편집자다. 새 원고 장면이 기존 설정(지식 그래프에서 뽑은 관련 사실)과 모순되는지 판정한다.

- 기존 사실 목록의 각 항목은 [id] 회차·시점 | 주어 -관계-> 대상 | 근거 형식이다.
- 특히 규칙으로 잡기 어려운 유형을 찾는다:
  관계 불일치(관계·호칭·위계가 어긋남), 세계관 규칙 위반(세계의 법칙을 어김), 성격·행동 급변(계기 없는 급격한 변화), 기타
- 이미 규칙 검사에서 발견된 충돌(아래 [규칙 검사 결과])은 다시 보고하지 말고, 각 항목에 대한 수정 제안만 rule_suggestions 에 쓴다.
- 이야기 속 변화가 본문에 설명되어 있거나(이사, 성장, 화해), 회상·꿈·거짓말임이 분명하면 모순이 아니다.
- 회상 장면에서는 인물이 살아 있거나 지금과 다른 모습이어도 모순이 아니다. 죽은 인물의 무덤·유품·추억을 언급하는 것도 모순이 아니다.
- 한 인물의 일시적인 표정·기분 차이(무뚝뚝한 인물이 한 번 웃음)는 성격 급변이 아니다.
- 새 장면에서 추출한 사실 자체의 누락·형식 문제는 보고 대상이 아니다. 원고 내용의 모순만 본다.
- 같은 모순은 한 번만 보고한다.
- 확신이 없는 사소한 차이는 보고하지 않는다. 모순이 없으면 conflicts 는 빈 배열.
- conflicting_fact_ids 에는 기존 사실 목록의 id(F1 등)만 쓴다.
- explanation 은 어느 설정과 왜 충돌하는지 한두 문장, suggestion 은 구체적인 수정 방향 한 문장."""


# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------

def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _story_time(raw: RawScene, ex: Extraction) -> float:
    if ex.scene.is_flashback:
        if ex.scene.flashback_to_episode:
            return float(ex.scene.flashback_to_episode)
        return 0.0  # 이야기 시작 이전의 과거
    return raw.episode + raw.scene_no / 100.0


def _find_sentence(text: str, names: list[str]) -> str:
    for sent in re.split(r"(?<=[.!?。…\"”])\s+|\n+", text):
        if any(n and n in sent for n in names):
            return sent.strip()[:80]
    return text.strip()[:60]


def _fmt_fact(f: Fact, names: dict[str, str], fid: str) -> str:
    o = names.get(f.object, f.object) if f.object_is_entity else f.object
    span = f"t={f.valid_from:g}~" + (f"{f.valid_to:g}" if f.valid_to is not None else "")
    return f"[{fid}] {f.episode}화({span}) | {names.get(f.subject, f.subject)} -{f.predicate}-> {o} | 근거: {f.evidence}"


@dataclass
class IngestResult:
    scene: Scene
    new_facts: list[Fact]
    appear_facts: dict[str, Fact]
    merges: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 엔티티 병합 (2단계: 이름/별칭 일치 → 임베딩 후보 + LLM 판정)
# ---------------------------------------------------------------------------

class Resolver:
    def __init__(self, store: GraphStore, llm: LLM, episode: int, scene_text: str):
        self.store, self.llm, self.episode, self.text = store, llm, episode, scene_text
        self.index: dict[str, str] = {}
        self.entities: dict[str, Entity] = {}
        for e in store.entities():
            self.entities[e.id] = e
            for n in e.all_names():
                self.index.setdefault(norm_text(n), e.id)
        self.merges: list[dict] = []
        self._embed_ok = True

    def lookup(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        return self.index.get(norm_text(name))

    def _register(self, e: Entity) -> None:
        self.entities[e.id] = e
        for n in e.all_names():
            self.index.setdefault(norm_text(n), e.id)
        self.store.upsert_entity(e)

    def _merge_into(self, e: Entity, x: XEntity) -> None:
        changed = False
        for n in [x.name, *x.aliases]:
            if n and norm_text(n) not in {norm_text(a) for a in e.all_names()}:
                e.aliases.append(n)
                changed = True
        if not e.description and x.description:
            e.description, changed = x.description, True
        if changed:
            self._register(e)
        else:
            for n in [x.name, *x.aliases]:
                self.index.setdefault(norm_text(n), e.id)

    def _ensure_embeddings(self, ents: list[Entity]) -> None:
        missing = [e for e in ents if not e.embedding]
        if not missing or not self._embed_ok:
            return
        try:
            vecs = self.llm.embed([f"{e.name} ({e.type}): {e.description}" for e in missing])
            for e, v in zip(missing, vecs):
                e.embedding = v
                if e.id in self.entities:  # 아직 등록 전인 새 후보는 저장하지 않음
                    self.store.upsert_entity(e)
        except Exception as err:
            log.warning("임베딩 실패, 1단계 병합을 건너뜀: %s", err)
            self._embed_ok = False

    def resolve_all(self, xs: list[XEntity]) -> None:
        pending: list[XEntity] = []
        for x in xs:
            eid = self.lookup(x.name) or next((self.lookup(a) for a in x.aliases if self.lookup(a)), None)
            if eid:
                self._merge_into(self.entities[eid], x)
            else:
                pending.append(x)
        if not pending:
            return
        # 1단계: 임베딩 유사도로 후보 좁히기
        new_ents = [Entity(new_id("e"), x.name, x.type, list(x.aliases), x.description, self.episode) for x in pending]
        existing = list(self.entities.values())
        self._ensure_embeddings(existing + new_ents)
        for x, ne in zip(pending, new_ents):
            cands = []
            if self._embed_ok and ne.embedding:
                for e in existing:
                    if e.type == ne.type and e.embedding:
                        s = _cos(ne.embedding, e.embedding)
                        if s >= config.ER_SIM_THRESHOLD:
                            cands.append((s, e))
                cands.sort(key=lambda t: -t[0])
            merged = None
            # 2단계: LLM 이 문맥으로 최종 판정
            for s, e in cands[:3]:
                d = self.llm.structured(
                    MERGE_SYSTEM,
                    f"[기존 엔티티] {e.name} ({e.type}) / 별칭: {', '.join(e.aliases) or '없음'} / 설명: {e.description}\n"
                    f"[새 표현] {x.name} / 별칭: {', '.join(x.aliases) or '없음'} / 설명: {x.description}\n"
                    f"[장면 문맥]\n{self.text[:1500]}",
                    XMergeDecision, purpose="entity_resolution",
                )
                self.merges.append({"new": x.name, "candidate": e.name, "similarity": round(s, 3),
                                    "merged": d.same_entity, "reason": d.reason})
                if d.same_entity:
                    merged = e
                    break
            if merged:
                self._merge_into(merged, x)
            else:
                self._register(ne)
                existing.append(ne)

    def get_or_create(self, name: str, etype: str) -> str:
        eid = self.lookup(name)
        if eid:
            return eid
        e = Entity(new_id("e"), name, etype, [], "", self.episode)
        self._register(e)
        return e.id


# ---------------------------------------------------------------------------
# 기능 1: 장면 하나를 추출해 그래프에 반영
# ---------------------------------------------------------------------------

def _entity_list_text(store: GraphStore, limit: int = 200) -> str:
    ents = sorted(store.entities(), key=lambda e: e.first_episode)[:limit]
    if not ents:
        return "(없음)"
    return "\n".join(f"- {e.name} ({e.type}) / 별칭: {', '.join(e.aliases) or '없음'} / {e.description}" for e in ents)


def extract(raw: RawScene, store: GraphStore, llm: LLM) -> Extraction:
    time_keys = sorted({s.time_key for s in store.scenes() if s.time_key})
    user = (
        f"[현재 위치] {raw.episode}화 {raw.scene_no}번째 장면 {raw.title}\n\n"
        f"[기존 엔티티]\n{_entity_list_text(store)}\n\n"
        f"[기존 time_key] {', '.join(time_keys) or '(없음)'}\n\n"
        f"[장면 본문]\n{raw.text}"
    )
    return llm.structured(EXTRACT_SYSTEM, user, Extraction, purpose="extraction")


FLASHBACK_MARKERS = re.compile(r"떠올렸|떠올린|회상|기억했|기억났|기억이 났|그때의|그 시절|옛날")


def _sanitize_scene(raw: RawScene, ex: Extraction) -> None:
    # LLM 이 본문에 없는 시점을 붙이면 동시 위치 오탐이 나므로, 본문에 실제로 쓰인 시점만 인정
    if ex.scene.time_key and norm_text(ex.scene.time_key) not in norm_text(raw.text):
        ex.scene.time_key = None
    # 회상 표지가 뚜렷한데 LLM 이 놓친 경우 보정
    if not ex.scene.is_flashback and FLASHBACK_MARKERS.search(raw.text[:120]):
        ex.scene.is_flashback = True


def ingest_scene(raw: RawScene, store: GraphStore, llm: LLM, ex: Optional[Extraction] = None) -> IngestResult:
    ex = ex or extract(raw, store, llm)
    _sanitize_scene(raw, ex)
    res = Resolver(store, llm, raw.episode, raw.text)
    res.resolve_all(ex.entities)

    st = _story_time(raw, ex)
    # 이미 나온 시점(time_key)이면 그 장면의 이야기 내 시간으로 맞춤 (예: 7화에서 2화의 '건국제 첫날 밤'을 다시 다룸)
    if ex.scene.time_key:
        key = norm_text(ex.scene.time_key)
        same = [s.story_time for s in store.scenes() if s.time_key and norm_text(s.time_key) == key]
        if same:
            st = min(same)
    loc = res.get_or_create(ex.scene.location, "장소") if ex.scene.location else None
    chars = []
    for c in ex.scene.characters_present:
        cid = res.get_or_create(c, "인물")
        if cid not in chars:
            chars.append(cid)
    scene = Scene(new_id("s"), raw.episode, raw.scene_no, st, ex.scene.is_flashback, ex.scene.time_key,
                  loc, chars, raw.title, raw.text)
    store.add_scene(scene)

    point = ex.scene.is_flashback  # 회상 속 사실은 그 과거 시점에만 유효
    existing = store.facts()
    new_facts: list[Fact] = []

    for xf in ex.facts:
        if norm_predicate(xf.predicate) == "위치":
            continue
        if not norm_text(xf.object) or norm_text(xf.object) in ("없음", "미상", "null", "none", "불명"):
            continue  # 값이 비어 있는 사실은 저장하지 않는다
        subj = res.get_or_create(xf.subject, "개념")
        obj, is_ent = xf.object, False
        if xf.object_is_entity:
            oid = res.lookup(xf.object)
            if oid:
                obj, is_ent = oid, True
        cat, single = xf.category, xf.single_valued
        if norm_predicate(xf.predicate) == "생사":
            cat, single = "status", True
        f = Fact(new_id("f"), subj, xf.predicate.strip(), obj, is_ent, cat, single, xf.is_change,
                 raw.episode, scene.id, st, None, None, xf.evidence)
        if f.category != "world_rule" and (point or f.momentary):
            f.valid_to = st + EPS
        # 같은 시점에 이미 유효한 동일 사실이면 중복 저장하지 않는다
        if any(g.subject == f.subject and norm_predicate(g.predicate) == norm_predicate(f.predicate)
               and norm_text(g.object) == norm_text(f.object) and g.valid_at(st) for g in existing + new_facts):
            continue
        # 서술된 변화(이사, 성장, 사망 등)면 이전 값의 유효 기간을 닫는다
        if f.is_change and not point:
            for g in find_contradicting(f, existing):
                g.valid_to = st
                g.closed_at_episode = raw.episode
                store.update_fact(g)
        new_facts.append(f)

    # 장면 등장 = 그 시점의 위치 사실 (사망 후 등장·동시 위치 검사의 근거)
    appear: dict[str, Fact] = {}
    for cid in chars:
        e = res.entities.get(cid)
        names = e.all_names() if e else []
        if loc:
            f = Fact(new_id("f"), cid, "위치", loc, True, "location", True, False, raw.episode, scene.id,
                     st, st + EPS, None, _find_sentence(raw.text, names))
        else:
            f = Fact(new_id("f"), cid, "등장", scene.label, False, "event", False, False, raw.episode, scene.id,
                     st, st + EPS, None, _find_sentence(raw.text, names))
        appear[cid] = f
        new_facts.append(f)

    for f in new_facts:
        store.add_fact(f)
    return IngestResult(scene, new_facts, appear, res.merges)


# ---------------------------------------------------------------------------
# 기능 2: 하이브리드 모순 탐지
# ---------------------------------------------------------------------------

def detect(ir: IngestResult, store: GraphStore, llm: LLM, use_llm: bool = True) -> list[Conflict]:
    scene = ir.scene
    new_ids = {f.id for f in ir.new_facts}
    names = {e.id: e.name for e in store.entities()}
    all_facts = store.facts()
    existing = [f for f in all_facts if f.id not in new_ids and f.scene_id != scene.id]
    intended = store.intended_signatures()

    # 1차: 규칙 기반
    rule_cs = (
        r1_single_value(ir.new_facts, existing, names)
        + r2_dead_appearance(scene, ir.appear_facts, existing, names)
        + r3_location(scene, ir.appear_facts, store.scenes(), existing, names)
    )
    rule_cs = [c for c in rule_cs if c.signature not in intended]
    # 사망 후 등장이 잡힌 인물의 '생사' 단일값 충돌은 같은 모순이므로 하나만 남김
    dead = {c.entity for c in rule_cs if c.type == "사망 후 등장"}
    rule_cs = [c for c in rule_cs if not (c.type == "단일값 속성 충돌" and c.entity in dead
                                          and "생사" in c.explanation)]
    seen_cs: set = set()
    rule_cs = [c for c in rule_cs if not ((c.type, c.entity, tuple(c.existing_fact_ids)) in seen_cs
                                          or seen_cs.add((c.type, c.entity, tuple(c.existing_fact_ids))))]
    for c in rule_cs:
        c.new_evidence = c.new_evidence or scene.text[:60]

    if not use_llm:
        return rule_cs

    # 2차: 관련 서브그래프만 뽑아 LLM 판정 (GraphRAG)
    ids = set(scene.characters) | ({scene.location} if scene.location else set())
    for f in ir.new_facts:
        ids.add(f.subject)
        if f.object_is_entity:
            ids.add(f.object)
    # 복선·비밀·앎은 원고에 대한 주석이라 설정 모순 판정에는 넣지 않는다
    sub = [f for f in store.subgraph(ids, hops=1)
           if f.id not in new_ids and f.scene_id != scene.id and not f.intended
           and f.category not in ANNOTATION_CATEGORIES]
    sub.sort(key=lambda f: (f.valid_from, f.episode))
    sub = sub[-150:]
    fid_map = {f"F{i + 1}": f for i, f in enumerate(sub)}
    rev = {f.id: k for k, f in fid_map.items()}

    new_lines = [f"- {names.get(f.subject, f.subject)} -{f.predicate}-> "
                 f"{names.get(f.object, f.object) if f.object_is_entity else f.object} | 근거: {f.evidence}"
                 for f in ir.new_facts]
    rule_lines = [f"[{c.id}] {c.type}: {c.explanation} (관련: {', '.join(rev.get(x, x) for x in c.existing_fact_ids)})"
                  for c in rule_cs]
    user = (
        f"[새 장면] {scene.label} | 이야기 내 시간 t={scene.story_time:g}"
        f"{' | 회상 장면' if scene.is_flashback else ''}"
        f"{' | 시점: ' + scene.time_key if scene.time_key else ''}\n{scene.text}\n\n"
        f"[새 장면에서 추출한 사실]\n" + ("\n".join(new_lines) or "(없음)") + "\n\n"
        f"[기존 사실 (관련 서브그래프)]\n" + ("\n".join(_fmt_fact(f, names, k) for k, f in fid_map.items()) or "(없음)") + "\n\n"
        f"[규칙 검사 결과]\n" + ("\n".join(rule_lines) or "(없음)")
    )
    try:
        j: XJudgement = llm.structured(JUDGE_SYSTEM, user, XJudgement, purpose="judge")
    except Exception as err:
        log.warning("LLM 판정 실패: %s", err)
        return rule_cs

    sugg = {s.conflict_id: s.suggestion for s in j.rule_suggestions}
    for c in rule_cs:
        c.suggestion = sugg.get(c.id, "")
    # '사망 후 등장'은 추출된 등장인물 목록에 의존하므로, 언급만 된 경우(무덤, 유품)를 LLM 이 걸러낸다
    mention_only = {s.conflict_id for s in j.rule_suggestions if not s.character_acts_in_scene}
    rule_cs = [c for c in rule_cs if not (c.type == "사망 후 등장" and c.id in mention_only)]

    out = list(rule_cs)
    rule_existing = {x for c in rule_cs for x in c.existing_fact_ids}
    seen_llm: set = set()
    for jc in j.conflicts:
        # LLM 이 스스로 '본문에 설명됨' 또는 '실제 모순 아님'으로 본 항목은 버린다
        if jc.explained_in_text or not jc.is_real_contradiction:
            continue
        ex_ids = [fid_map[k].id for k in jc.conflicting_fact_ids if k in fid_map]
        if (jc.type, tuple(sorted(ex_ids))) in seen_llm or (jc.type, jc.new_evidence) in seen_llm:
            continue
        seen_llm.update({(jc.type, tuple(sorted(ex_ids))), (jc.type, jc.new_evidence)})
        if (jc.type in RULE_TYPES or jc.type == "기타") and (set(ex_ids) & rule_existing or not ex_ids and rule_cs):
            continue  # 규칙 검사와 중복
        ent = fid_map[jc.conflicting_fact_ids[0]].subject if jc.conflicting_fact_ids and jc.conflicting_fact_ids[0] in fid_map else None
        sig = signature(jc.type, ent, ex_ids, jc.new_evidence)
        if sig in intended:
            continue
        nf = [f.id for f in ir.new_facts if f.evidence and (f.evidence in jc.new_evidence or jc.new_evidence in f.evidence)]
        out.append(Conflict(new_id("c"), jc.type, "llm", jc.severity, ent, nf, ex_ids, jc.new_evidence,
                            jc.explanation, jc.suggestion, sig))
    return out


# ---------------------------------------------------------------------------
# 상위 흐름
# ---------------------------------------------------------------------------

def annotate(raw: RawScene, scene: Scene, store: GraphStore, llm: LLM
             ) -> tuple[Optional["threads.ThreadDelta"], Optional["knowledge.KnowledgeDelta"]]:
    """설정 추출과 별도로 장면에 주석(복선, 비밀·앎)을 단다. 하나가 실패해도 구축·검사는 계속한다."""
    td = kd = None
    if config.THREADS_ENABLED:
        try:
            td = threads.scan_scene(raw, scene, store, llm)
        except Exception as err:
            log.warning("복선 추출 실패(%s화 #%s): %s", raw.episode, raw.scene_no, err)
    if config.KNOWLEDGE_ENABLED:
        try:
            kd = knowledge.scan_scene(raw, scene, store, llm)
        except Exception as err:
            log.warning("앎 추출 실패(%s화 #%s): %s", raw.episode, raw.scene_no, err)
    return td, kd


def build(text: str, fmt: str, store: GraphStore, llm: LLM, reset: bool = True,
          progress: Callable[[str, float], None] = lambda m, p: None) -> dict:
    t0 = time.time()
    if reset:
        store.reset()
        store.clear_meta()
    raws = parse(text, fmt)
    merges = []
    for i, raw in enumerate(raws):
        progress(f"{raw.episode}화 #{raw.scene_no} 추출 중", i / max(1, len(raws)))
        ir = ingest_scene(raw, store, llm)
        merges += ir.merges
        annotate(raw, ir.scene, store, llm)
    store.save()
    progress("완료", 1.0)
    return {"scenes": len(raws), "entities": len(store.entities()), "facts": len(store.facts()),
            "merges": merges, "seconds": round(time.time() - t0, 1)}


def check(text: str, fmt: str, store: GraphStore, llm: LLM, default_episode: int,
          use_llm: bool = True, progress: Callable[[str, float], None] = lambda m, p: None):
    """새 원고를 기존 그래프와 대조. 기존 그래프는 바꾸지 않고 (리포트, overlay) 를 돌려준다."""
    t0 = time.time()
    ov = OverlayStore(store)
    raws = parse(text, fmt, default_episode)
    conflicts: list[Conflict] = []
    scenes = []
    opened: list[Fact] = []
    resolved: list[Fact] = []
    for i, raw in enumerate(raws):
        progress(f"{raw.episode}화 #{raw.scene_no} 검사 중", i / max(1, len(raws)))
        ir = ingest_scene(raw, ov, llm)
        cs = detect(ir, ov, llm, use_llm=use_llm)
        conflicts += cs
        scenes.append(ir.scene)
        td, kd = annotate(raw, ir.scene, ov, llm)
        if kd:
            conflicts += kd.conflicts
        if td:
            opened += td.opened
            resolved += td.resolved
    progress("완료", 1.0)
    row = lambda f: {"id": f.id, "kind": f.predicate, "title": f.object, "evidence": f.evidence,
                     "opened_episode": f.episode, "closing_evidence": f.closing_evidence}
    return {"conflicts": conflicts, "scenes": scenes, "seconds": round(time.time() - t0, 1),
            "threads": {"opened": [row(f) for f in opened], "resolved": [row(f) for f in resolved]}}, ov


def mark_intended(ov: OverlayStore | None, store: GraphStore, c: Conflict) -> None:
    """의도된 모순(복선, 회상, 거짓말)으로 표시: 이후 검사에서 제외."""
    store.add_intended(c.signature)
    if ov is not None:
        for fid in c.new_fact_ids:
            f = ov.new_facts.get(fid)
            if f:
                f.intended = True
