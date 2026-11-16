"""그래프에 저장되는 도메인 객체와 LLM 구조화 출력 스키마."""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Literal, Optional

from pydantic import BaseModel, Field


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# 그래프 도메인 객체
# ---------------------------------------------------------------------------

# 순간적인 사실(그 장면에서만 참)과 지속되는 사실(바뀔 때까지 참)을 구분한다.
MOMENTARY_CATEGORIES = {"location", "event"}
# 설정이 아니라 원고에 대한 주석인 사실: 복선(thread), 비밀(secret), 인물의 앎(knowledge). 모순 판정 입력에서 뺀다.
ANNOTATION_CATEGORIES = {"thread", "secret", "knowledge"}


@dataclass
class Entity:
    id: str
    name: str
    type: str
    aliases: list[str] = field(default_factory=list)
    description: str = ""
    first_episode: int = 0
    embedding: Optional[list[float]] = None

    def all_names(self) -> list[str]:
        return [self.name, *self.aliases]

    def to_dict(self, with_embedding: bool = False) -> dict:
        d = asdict(self)
        if not with_embedding:
            d.pop("embedding", None)
        return d


@dataclass
class Scene:
    id: str
    episode: int            # 서술 순서: 몇 화
    scene_no: int           # 서술 순서: 그 화의 몇 번째 장면
    story_time: float       # 이야기 내 시간 (회상이면 과거 값)
    is_flashback: bool
    time_key: Optional[str]  # "건국제 첫날 밤"처럼 명시적으로 특정된 시점
    location: Optional[str]  # 엔티티 id
    characters: list[str]    # 장면에 직접 등장해 행동/대화하는 인물 id
    title: str = ""
    text: str = ""

    @property
    def label(self) -> str:
        return f"{self.episode}화 #{self.scene_no}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["label"] = self.label
        return d


@dataclass
class Fact:
    """(주어, 관계, 대상) 트리플 + 시간 정보.

    서술 순서: episode / scene_id
    이야기 내 시간: valid_from ~ valid_to (valid_to=None 이면 아직 유효)
    """

    id: str
    subject: str              # 엔티티 id
    predicate: str
    object: str               # 엔티티 id 또는 리터럴 값
    object_is_entity: bool
    category: str             # attribute | relation | status | location | event | world_rule
    single_valued: bool
    is_change: bool           # 이야기 안에서 실제로 바뀐 것(이사, 성장 등)인지
    episode: int
    scene_id: str
    valid_from: float
    valid_to: Optional[float] = None
    closed_at_episode: Optional[int] = None  # 몇 화에서 다른 사실로 대체되었는지(서술 순서)
    evidence: str = ""
    intended: bool = False    # 작가가 "의도됨"으로 표시한 사실(복선, 거짓말 등)
    last_episode: Optional[int] = None  # 복선: 마지막으로 언급된 회차
    closing_evidence: str = ""          # 복선: 회수된 원문

    @property
    def momentary(self) -> bool:
        return self.category in MOMENTARY_CATEGORIES

    def valid_at(self, t: float) -> bool:
        if self.valid_from > t:
            return False
        return self.valid_to is None or t < self.valid_to

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Conflict:
    id: str
    type: str                 # 단일값 속성 충돌 | 사망 후 등장 | 동시 위치 충돌 | 관계 불일치 | 세계관 규칙 위반 | 성격·행동 급변 | 기타
    source: str               # rule | llm
    severity: str             # 높음 | 중간 | 낮음
    entity: Optional[str]     # 관련 엔티티 id
    new_fact_ids: list[str]
    existing_fact_ids: list[str]
    new_evidence: str
    explanation: str
    suggestion: str = ""
    signature: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# 정규화
# ---------------------------------------------------------------------------

PREDICATE_SYNONYMS = {
    "눈동자색": "눈색", "눈동자": "눈색", "눈빛색": "눈색", "눈": "눈색",
    "머리카락색": "머리색", "머리칼색": "머리색", "머리": "머리색", "머리카락": "머리색",
    "생존여부": "생사", "생사여부": "생사", "상태": "생사",
    "사는곳": "거주지", "주거지": "거주지", "집": "거주지",
    "직책": "직위", "계급": "직위",
    "현재위치": "위치", "있는곳": "위치",
    "출생지": "출신지", "고향": "출신지",
}

DEAD_VALUES = {"사망", "죽음", "죽었다", "사망함", "dead"}
ALIVE_VALUES = {"생존", "살아있음", "부활", "alive"}


def norm_text(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"[\s\"'“”‘’.,!?·()\[\]]", "", s)
    return s


def norm_predicate(p: str) -> str:
    n = norm_text(p)
    return PREDICATE_SYNONYMS.get(n, n)


def is_dead_value(v: str) -> bool:
    return norm_text(v) in DEAD_VALUES


def is_alive_value(v: str) -> bool:
    return norm_text(v) in ALIVE_VALUES


# ---------------------------------------------------------------------------
# LLM 구조화 출력 스키마 (OpenAI Structured Outputs)
# ---------------------------------------------------------------------------

EntityType = Literal["인물", "장소", "사물", "집단", "개념"]
Category = Literal["attribute", "relation", "status", "location", "event", "world_rule"]


class XEntity(BaseModel):
    name: str = Field(description="대표 이름. 기존 엔티티와 같은 대상이면 기존 대표 이름을 그대로 쓴다.")
    type: EntityType
    aliases: list[str] = Field(description="이 장면에서 이 대상을 가리킨 다른 표현(호칭, 별명, 직함)")
    description: str = Field(description="한 문장 설명")


class XFact(BaseModel):
    subject: str = Field(description="주어 엔티티의 대표 이름")
    predicate: str = Field(description="관계/속성 이름. 표준 어휘가 있으면 그것을 쓴다.")
    object: str = Field(description="대상 엔티티의 대표 이름 또는 값")
    object_is_entity: bool
    category: Category
    single_valued: bool = Field(description="같은 시점에 값이 하나만 가능한 속성/관계이면 true (예: 눈색, 생사, 거주지, 아버지)")
    is_change: bool = Field(description="본문이 이 값이 이야기 안에서 '바뀌었다'고 서술하면 true (이사, 성장, 승진, 사망 등)")
    evidence: str = Field(description="근거가 되는 원문 구절(짧게, 원문 그대로)")


class XScene(BaseModel):
    is_flashback: bool = Field(description="회상/과거 장면이면 true")
    flashback_to_episode: Optional[int] = Field(description="회상이 이전 회차의 사건을 다시 보여주는 경우 그 회차 번호, 아니면 null")
    time_key: Optional[str] = Field(description="이야기 내 시점이 명시적으로 특정되면 짧은 표준 표현(기존 time_key 재사용), 아니면 null")
    location: Optional[str] = Field(description="장면의 주된 장소 이름, 없으면 null")
    characters_present: list[str] = Field(description="이 장면에 직접 등장해 행동하거나 말하는 인물의 대표 이름(언급만 된 인물 제외)")


class Extraction(BaseModel):
    scene: XScene
    entities: list[XEntity]
    facts: list[XFact]


class XMergeDecision(BaseModel):
    same_entity: bool
    reason: str


class XJudgedConflict(BaseModel):
    type: Literal["관계 불일치", "세계관 규칙 위반", "성격·행동 급변", "단일값 속성 충돌", "사망 후 등장", "동시 위치 충돌", "기타"]
    new_evidence: str = Field(description="새 원고에서 문제가 되는 구절(원문 그대로)")
    conflicting_fact_ids: list[str] = Field(description="충돌하는 기존 사실 id 목록 (예: F3)")
    severity: Literal["높음", "중간", "낮음"]
    explanation: str
    explained_in_text: bool = Field(description="새 장면 본문이 이 차이의 경위를 스스로 설명하거나(배웠다, 옮겼다, 변했다), 회상·꿈·단순 언급이면 true")
    is_real_contradiction: bool = Field(description="위 설명을 다시 읽고, 기존 설정과 양립할 수 없는 실제 모순이라고 확신할 때만 true")
    suggestion: str


class XRuleSuggestion(BaseModel):
    conflict_id: str
    character_acts_in_scene: bool = Field(description="'사망 후 등장' 항목에서만 의미가 있다. 그 인물이 이 장면의 현재 시점에 직접 행동하거나 말하면 true, 무덤·유품·추억·이름으로 언급만 되면 false. 다른 유형은 true")
    suggestion: str


class XJudgement(BaseModel):
    conflicts: list[XJudgedConflict]
    rule_suggestions: list[XRuleSuggestion]


class XQAEntities(BaseModel):
    entities: list[str]


class XAnswer(BaseModel):
    answer: str
    cited_fact_ids: list[str]


class XBaselineConflict(BaseModel):
    type: Literal["관계 불일치", "세계관 규칙 위반", "성격·행동 급변", "단일값 속성 충돌", "사망 후 등장", "동시 위치 충돌", "앎의 모순", "기타"]
    new_evidence: str
    existing_evidence: str
    explanation: str


class XBaseline(BaseModel):
    conflicts: list[XBaselineConflict]
