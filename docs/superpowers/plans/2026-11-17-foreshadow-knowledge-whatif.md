# 복선 장부 · 만약에 · 인물별 앎 추적 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 설정 모순 검사기에 복선 장부(A), 만약에 영향 분석(C), 인물별 앎 추적(B)을 더해 11/24 제출본을 만든다.

**Architecture:** 복선·비밀·앎을 새 범주의 `Fact`로 저장해 기존 시간축 그래프, 임시 레이어(`OverlayStore`), "의도됨" 표시를 그대로 재사용한다. 추출은 기능별 별도 LLM 호출(`app/threads.py`, `app/knowledge.py`)이고 `pipeline.build`/`check`가 장면마다 부른다. 만약에(`app/whatif.py`)는 저장 없이 가정한 사실 하나를 만들어 기존 규칙을 나중 장면들에 적용한다.

**Tech Stack:** Python 3.12, FastAPI, pydantic v2, OpenAI Structured Outputs(`LLM.structured`), Neo4j Aura 또는 파일 저장소, 프런트는 `static/index.html` 한 파일 + Cytoscape.js. 테스트는 pytest와 `tests/test_core.py`의 `FakeLLM`.

**Spec:** `docs/superpowers/specs/2026-11-17-foreshadow-knowledge-whatif-design.md`

## Global Constraints

- 기존 추출·판정 프롬프트(`EXTRACT_SYSTEM`, `JUDGE_SYSTEM`)와 `Extraction` 스키마는 바꾸지 않는다.
- 새 사실 범주는 정확히 `"thread"`, `"secret"`, `"knowledge"`. 모두 `single_valued=False`, `is_change=False`.
- 새 사실의 `subject`는 반드시 저장소에 있는 엔티티 id다(Neo4j는 주어 엔티티가 없으면 사실을 저장하지 못한다).
- 새 LLM 호출이 실패해도 `build`와 `check`는 끝까지 돈다. 실패는 `log.warning`으로만 남긴다.
- 실행은 프로젝트 폴더에서 `.venv\Scripts\python.exe -m pytest -q`. 시작 시점에 12개가 통과한다.
- 화면 문구는 "~합니다" 체, 색과 글꼴은 `docs/brand-guidelines.md`의 토큰만 쓴다. 빨간 펜(`--danger`)은 모순과 잠든 복선에만.
- 설정 키: `THREADS_ENABLED`(기본 `1`), `THREAD_DORMANT_EPISODES`(기본 `20`), `KNOWLEDGE_ENABLED`(기본 `1`).
- 커밋 메시지는 `feat:`/`test:`/`docs:` 접두어. `.env`와 웹소설 원고 파일은 커밋하지 않는다.

## Review Focus

1. LLM이 목록에 없는 복선·비밀 id(`T9`, `K9`)를 돌려준다 → 그 항목만 무시하고 나머지는 처리한다. (Task 1, Task 6)
2. 복선·앎 호출이 예외를 던진다 → 구축과 검사는 계속되고 기존 모순 결과는 그대로 나온다. (Task 2)
3. 그래프가 비어 있거나 기능을 켜기 전에 만든 그래프다 → 장부는 빈 목록, 만약에는 안내 문구를 돌려주고 500을 내지 않는다. (Task 1, Task 4)
4. 만약에 질문이 그래프에 없는 인물을 가리키거나 해석되지 않는다 → `ok: false`와 안내 문구. (Task 4)
5. 복선·비밀 사실이 모순 판정 LLM의 입력에 섞여 기존 판정을 흔든다 → 판정 프롬프트에 새 범주의 사실이 들어가지 않는다. (Task 2)

---

## 파일 구조

| 파일 | 책임 | 과제 |
|---|---|---|
| `app/models.py` | `Fact`에 선택 필드 2개, `ANNOTATION_CATEGORIES` | 1 |
| `app/config.py` | 설정 키 3개 | 1, 6 |
| `app/threads.py` (신규) | 복선 추출·회수·장부 | 1 |
| `app/whatif.py` (신규) | 가정 해석, 영향 계산, 설명 | 4 |
| `app/knowledge.py` (신규) | 비밀·앎 추출, 앎의 모순 규칙 | 6 |
| `app/pipeline.py` | `build`/`check`에서 위 모듈 호출, 판정 입력에서 새 범주 제외 | 2, 7 |
| `app/store.py` | Neo4j에서 새 선택 필드 기본값 | 1 |
| `app/main.py` | `/api/threads`, `/api/whatif` | 3, 5 |
| `static/index.html` | 탭 2개, 장부·만약에 화면, 엔티티 상세의 "아는 비밀" | 3, 5, 7 |
| `eval/run_threads_eval.py` (신규), `eval/run_eval.py` | 평가 | 3, 8 |
| `static/timeline3d.js` (신규, 선택) | 시간축 3D 보기 | 9 |
| `tests/test_core.py` | `FakeLLM` 확장 | 1 |
| `tests/test_threads.py`, `tests/test_whatif.py`, `tests/test_knowledge.py` (신규) | 기능별 테스트 | 1~7 |

## 일정

| 날짜 | 과제 |
|---|---|
| 11/17 | 발표 (이 계획 범위 밖). 발표 자료를 먼저 만든다 |
| 11/18 | Task 0, 1 |
| 11/19 | Task 2, 3 |
| 11/20 | Task 4, 5 |
| 11/21~22 | Task 6, 7, 8 |
| 11/23 | Task 9(선택), Task 10 |
| 11/24 | 제출, 예비 시간 |

---

### Task 0: 저장소 초기화

**Files:**
- Create: `.git/` (프로젝트 폴더는 아직 git 저장소가 아니다)

- [ ] **Step 1: `.gitignore`에 `.env`, `.venv/`, `data/graph_memory.json`, `data/state.json`, `eval/*_graph.json`이 있는지 확인하고 없으면 추가**
- [ ] **Step 2: 테스트 기준선 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `12 passed`

- [ ] **Step 3: 초기 커밋**

```bash
git init
git add -A
git status --short | findstr /i ".env"
git commit -m "chore: 11/17 발표 시점 기준선"
```
Expected: `findstr` 출력에 `.env.example`만 있고 `.env`는 없다.

---

### Task 1: 복선 모듈 (`app/threads.py`)

**Files:**
- Create: `app/threads.py`, `tests/test_threads.py`
- Modify: `app/models.py`(`Fact`), `app/config.py`, `app/store.py`(`Neo4jStore._fact`), `tests/test_core.py`(`FakeLLM`)

**Interfaces:**
- Consumes: `RawScene`, `Scene`, `Fact`, `GraphStore`, `new_id`, `norm_text`, `LLM.structured(system, user, schema, purpose=...)`.
- Produces:
  - `models.ANNOTATION_CATEGORIES = {"thread", "secret", "knowledge"}`
  - `Fact.last_episode: Optional[int] = None`, `Fact.closing_evidence: str = ""`
  - `config.THREADS_ENABLED: bool`, `config.THREAD_DORMANT_EPISODES: int`
  - `threads.XNewThread(title: str, kind: Literal["수수께끼","약속","물건","예고","기타"], subject: str, evidence: str)`
  - `threads.XThreadRef(thread_id: str, evidence: str)`
  - `threads.XThreadScan(new_threads: list[XNewThread], resolved: list[XThreadRef], mentioned: list[str])`
  - `threads.ThreadDelta(opened: list[Fact], resolved: list[Fact], mentioned: list[Fact])` (dataclass)
  - `threads.open_threads(store) -> list[Fact]` — `category == "thread"`, `valid_to is None`, `not intended`, `(valid_from, id)` 순
  - `threads.find_entity(name: str, store) -> str | None` — 이름·별칭(`norm_text` 비교)이 일치하는 엔티티 id, 없으면 `None`
  - `threads.resolve_entity(name: str, scene: Scene, store) -> str | None` — `find_entity` 결과, 없으면 `scene.characters[0]`, 그것도 없으면 `scene.location`, 그것도 없으면 `None`
  - `threads.scan_scene(raw: RawScene, scene: Scene, store, llm) -> ThreadDelta`
  - `threads.ledger(store, dormant_after: int) -> dict`
  - `FakeLLM(extractions, scripted=None)` — `scripted: dict[type, list]`, `self.calls: list[tuple[type, str]]`

- [ ] **Step 1: `FakeLLM` 확장 (`tests/test_core.py`)**

`structured`가 `(schema, user)`를 `self.calls`에 기록하고, `scripted[schema]`에 남은 응답이 있으면 그것을 꺼내 돌려준다. 없으면 기존 동작을 하되, 이름이 `XThreadScan`이면 빈 스캔(`new_threads=[], resolved=[], mentioned=[]`), `XKnowledgeScan`이면 빈 스캔(`new_secrets=[], learns=[], uses=[]`)을 돌려준다(스키마 클래스의 `__name__`으로 비교해 순환 import를 피한다).

- [ ] **Step 2: 실패하는 테스트 작성 (`tests/test_threads.py`)**

```python
from app.adapters import parse
from app.store import MemoryStore
from app.threads import XNewThread, XThreadRef, XThreadScan, ledger, open_threads, scan_scene
from tests.test_core import BASE, FakeLLM, base_store, names


def _scene(st, ep, no=1):
    return next(s for s in st.scenes() if (s.episode, s.scene_no) == (ep, no))


def _scan(new=(), resolved=(), mentioned=()):
    return XThreadScan(new_threads=list(new), resolved=list(resolved), mentioned=list(mentioned))


LETTER = XNewThread(title="검은 편지의 발신인", kind="수수께끼", subject="레아", evidence="검은 편지")


def test_thread_opens_then_resolves():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [
        _scan(new=[LETTER]),
        _scan(resolved=[XThreadRef(thread_id="T1", evidence="편지는 카일이 보낸 것이었다")]),
    ]})
    t = scan_scene(raws[0], _scene(st, 1, 1), st, llm).opened[0]
    assert (t.category, t.predicate, t.object, t.valid_to, t.last_episode) == ("thread", "수수께끼", "검은 편지의 발신인", None, 1)
    assert t.subject == names(st)["레아"] and not t.single_valued
    assert [x.id for x in open_threads(st)] == [t.id]
    r = scan_scene(raws[3], _scene(st, 3, 1), st, llm).resolved[0]
    assert r.id == t.id and r.closed_at_episode == 3 and r.valid_to is not None
    assert r.closing_evidence == "편지는 카일이 보낸 것이었다" and open_threads(st) == []


def test_unknown_thread_id_and_duplicate_title_are_ignored():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [
        _scan(new=[LETTER]),
        _scan(new=[LETTER], resolved=[XThreadRef(thread_id="T9", evidence="x")], mentioned=["T7"]),
    ]})
    scan_scene(raws[0], _scene(st, 1, 1), st, llm)
    d = scan_scene(raws[1], _scene(st, 1, 2), st, llm)
    assert (d.opened, d.resolved, d.mentioned) == ([], [], []) and len(open_threads(st)) == 1


def test_ledger_marks_dormant_and_mention_resets():
    st, raws = base_store(), parse(BASE)
    llm = FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER]), _scan(mentioned=["T1"])]})
    scan_scene(raws[0], _scene(st, 1, 1), st, llm)
    row = ledger(st, dormant_after=2)["threads"][0]
    assert ledger(st, 2)["current_episode"] == 3
    assert (row["status"], row["opened_episode"], row["dormant_for"], row["is_dormant"]) == ("open", 1, 2, True)
    assert (row["title"], row["kind"], row["entity_name"], row["opened_scene"]) == ("검은 편지의 발신인", "수수께끼", "레아", "1화 #1")
    scan_scene(raws[3], _scene(st, 3, 1), st, llm)
    row = ledger(st, 2)["threads"][0]
    assert (row["last_episode"], row["dormant_for"], row["is_dormant"]) == (3, 0, False)


def test_ledger_on_empty_store_and_dismissed_thread():
    assert ledger(MemoryStore(persist=False), 20) == {"current_episode": 0, "threads": []}
    st, raws = base_store(), parse(BASE)
    t = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER])]})).opened[0]
    t.intended = True
    st.update_fact(t)
    assert ledger(st, 20)["threads"] == [] and open_threads(st) == []
```

- [ ] **Step 3: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_threads.py -q`
Expected: FAIL (`ModuleNotFoundError: app.threads`)

- [ ] **Step 4: `models.py`, `config.py`, `store.py` 수정**

`Fact`에 `last_episode: Optional[int] = None`, `closing_evidence: str = ""`를 맨 뒤에 추가. `ANNOTATION_CATEGORIES` 상수 추가. `config`에 `THREADS_ENABLED = os.getenv("THREADS_ENABLED", "1") != "0"`, `THREAD_DORMANT_EPISODES = int(os.getenv("THREAD_DORMANT_EPISODES", "20"))`. `Neo4jStore._fact`에 `d.setdefault("last_episode", None)` 추가(Neo4j는 null 속성을 저장하지 않는다).

- [ ] **Step 5: `app/threads.py` 구현**

`scan_scene` 규칙:
- 프롬프트에 열린 복선을 `open_threads` 순서대로 `T1, T2, …`로 번호 붙여 넣는다(제목, 종류, 심은 회차). 장면의 등장인물·알려진 엔티티 이름 목록도 넣는다.
- `new_threads`: 회상 장면(`scene.is_flashback`)에서는 새 복선을 만들지 않는다. 열린 복선 중 `norm_text(title)`이 같은 것이 있으면 건너뛴다. `resolve_entity`가 `None`이면 건너뛴다. 사실은 `Fact(new_id("f"), subject, kind, title, False, "thread", False, False, raw.episode, scene.id, scene.story_time, evidence=..., last_episode=raw.episode)`.
- `resolved`: 번호가 목록에 없으면 무시. `valid_to = max(scene.story_time, valid_from + 0.001)`, `closed_at_episode = raw.episode`, `closing_evidence`, `last_episode = raw.episode`, `store.update_fact`.
- `mentioned`: 번호가 목록에 없으면 무시. `last_episode = max(기존, raw.episode)`, `store.update_fact`.
- `llm.structured(THREAD_SYSTEM, user, XThreadScan, purpose="threads")`.

`THREAD_SYSTEM`에 그대로 넣을 규칙:
```
- 복선은 "독자가 나중에 답을 기대하게 되는 것"만이다: 밝혀지지 않은 정체·이유(수수께끼), 인물이 한 약속(약속),
  의미심장하게 등장했지만 쓰임이 나오지 않은 물건(물건), 예언·경고(예고).
- 그 장면 안에서 바로 풀리는 것, 단순한 배경 묘사, 이미 목록에 있는 복선은 new_threads 에 넣지 않는다.
- resolved 는 목록의 복선이 이 장면에서 실제로 답을 얻었을 때만. 다시 언급되기만 했으면 mentioned 에 넣는다.
- subject 는 주어진 이름 목록에서 고른다. evidence 는 원문 그대로 40자 이내.
- 확신이 없으면 넣지 않는다. 없으면 빈 배열.
```

`ledger` 반환 형식: `{"current_episode": int, "threads": [row]}`. `current_episode`는 장면의 최대 회차(장면이 없으면 0). `row` 키: `id, kind, title, entity, entity_name, opened_episode, opened_scene, evidence, status("open"|"resolved"), resolved_episode, closing_evidence, last_episode, dormant_for, is_dormant`. `dormant_for = current_episode - (last_episode or opened_episode)`(회수된 것은 0), `is_dormant = status == "open" and dormant_for >= dormant_after`. `intended` 사실은 뺀다. 정렬: 잠든 것(`dormant_for` 큰 순) → 열린 것 → 회수된 것(`resolved_episode` 큰 순).

- [ ] **Step 6: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `16 passed`

- [ ] **Step 7: 커밋**

```bash
git add app/threads.py app/models.py app/config.py app/store.py tests/
git commit -m "feat: 복선 추출·회수·장부 모듈"
```

---

### Task 2: 구축·검사에 복선 연결

**Files:**
- Modify: `app/pipeline.py`(`build`, `check`, `detect`의 서브그래프 필터)
- Test: `tests/test_threads.py`

**Interfaces:**
- Consumes: Task 1의 `threads.scan_scene`, `ThreadDelta`, `config.THREADS_ENABLED`, `ANNOTATION_CATEGORIES`.
- Produces:
  - `check(...)`가 돌려주는 리포트에 `"threads": {"opened": [dict], "resolved": [dict]}` 추가. 각 dict 키: `id, kind, title, evidence, opened_episode, closing_evidence`.
  - `detect`가 판정 LLM에 넘기는 `sub`에서 `f.category in ANNOTATION_CATEGORIES`인 사실을 제외.

- [ ] **Step 1: 실패하는 테스트 추가**

```python
from app.pipeline import build, check
from app.models import XJudgement
from tests.test_core import E, X


def test_build_and_check_collect_threads_and_keep_them_out_of_judge():
    st = base_store()
    llm = FakeLLM([X(["레아"], ents=[E("레아")])], scripted={XThreadScan: [_scan(new=[LETTER])]})
    rep, ov = check("레아는 검은 편지를 받았다.", "novel", st, llm, 4)
    assert [t["title"] for t in rep["threads"]["opened"]] == ["검은 편지의 발신인"] and rep["threads"]["resolved"] == []
    assert open_threads(st) == [] and len(open_threads(ov)) == 1       # 반영 전에는 기존 그래프에 없다
    ov.commit()
    llm2 = FakeLLM([X(["레아"], ents=[E("레아")])])
    check("레아가 창밖을 보았다.", "novel", st, llm2, 5)
    judge_prompt = next(u for s, u in llm2.calls if s is XJudgement)
    assert "검은 편지의 발신인" not in judge_prompt


def test_thread_scan_failure_does_not_break_check():
    class Boom(FakeLLM):
        def structured(self, system, user, schema, purpose="", model=None, retries=0):
            if schema is XThreadScan:
                raise RuntimeError("rate limit")
            return super().structured(system, user, schema, purpose, model, retries)
    st = base_store()
    rep, _ = check("카일이 웃었다.", "novel", st, Boom([X(["카일"], loc="왕궁", ents=[E("카일")])]), 4)
    assert [c.type for c in rep["conflicts"]] == ["사망 후 등장"] and rep["threads"] == {"opened": [], "resolved": []}
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_threads.py -q`
Expected: 새 테스트 2개 FAIL (`KeyError: 'threads'`)

- [ ] **Step 3: `pipeline.py` 수정**

`build`와 `check`의 장면 루프에서 `ingest_scene` 다음에, `config.THREADS_ENABLED`이면 `threads.scan_scene(raw, ir.scene, <store 또는 ov>, llm)`을 `try/except Exception`으로 감싸 부른다(실패 시 `log.warning("복선 추출 실패: %s", err)`). `check`는 장면별 `ThreadDelta`를 모아 리포트에 넣는다. `detect`의 `sub` 필터에 범주 제외 조건을 더한다.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `18 passed`

- [ ] **Step 5: 커밋**

```bash
git add app/pipeline.py tests/test_threads.py
git commit -m "feat: 구축·검사에서 복선 장부 갱신"
```

---

### Task 3: 복선 장부 API·화면·평가

**Files:**
- Modify: `app/main.py`, `static/index.html`
- Create: `data/sample_threads.md`, `data/thread_cases.json`, `eval/run_threads_eval.py`
- Test: `tests/test_threads.py`

**Interfaces:**
- Consumes: `threads.ledger`, `check` 리포트의 `threads`.
- Produces:
  - `GET /api/threads?dormant=<int>` → `ledger(...)` 결과 + `"dormant_after": int`. `dormant` 생략 시 `config.THREAD_DORMANT_EPISODES`.
  - `POST /api/threads/{fact_id}/dismiss` → `{"ok": true}`. 해당 사실을 `intended=True`로 저장. 없거나 `category != "thread"`이면 404.
  - `/api/check` 작업 결과에 `threads` 키를 그대로 전달.

- [ ] **Step 1: API 테스트 추가 (FastAPI `TestClient`, 저장소는 `store_mod._store`를 `base_store()`로 바꿔 끼운다)**

```python
from fastapi.testclient import TestClient
from app import main, store as store_mod


def test_threads_api(monkeypatch):
    st, raws = base_store(), parse(BASE)
    t = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XThreadScan: [_scan(new=[LETTER])]})).opened[0]
    monkeypatch.setattr(store_mod, "_store", st)
    c = TestClient(main.app)
    r = c.get("/api/threads", params={"dormant": 2}).json()
    assert r["dormant_after"] == 2 and [x["is_dormant"] for x in r["threads"]] == [True]
    assert c.post(f"/api/threads/{t.id}/dismiss").json() == {"ok": True}
    assert c.get("/api/threads").json()["threads"] == []
    assert c.post("/api/threads/nope/dismiss").status_code == 404
```

- [ ] **Step 2: 실패 확인 → `main.py`에 두 엔드포인트 구현 → 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `19 passed`

- [ ] **Step 3: 화면 (`static/index.html`)**

- 탭을 6칸으로: `.tabs`를 `grid-template-columns: repeat(3, 1fr)`로 바꾸고 둘째 줄 위에 1px 괘선. `05 복선 장부` 탭 추가(`data-t="threads"`, 패널 `#p-threads`). 탭 전환 선택자 목록에 `#p-threads` 추가.
- 패널: 안내 문장 "심어 놓고 아직 회수하지 않은 복선을 회차 순으로 보여 줍니다.", 숫자 입력 `#t-dormant`(라벨 "잠듦 기준 · 화"), 버튼 "장부 새로 고침". 탭을 열 때와 그래프 구축·반영이 끝났을 때 자동으로 불러온다.
- `#report`에 그린다: 제목 "복선 장부", 오른쪽 건수는 잠든 복선 수. 항목은 기존 `.card`: 머리줄에 `№`, 상태 라벨(`잠듦 · N화째`는 `.tag.high`, `열림`, `회수됨`), 종류. `h4`는 제목. `.quote`에 "심은 곳 · 12화 #1"과 근거 원문, 회수된 것은 `.quote`에 "회수 · 58화"와 `closing_evidence`. 열린 항목에만 `.btn.ghost.sm` "복선 아님"(dismiss 호출 후 다시 그림). 잠든 항목만 `.card.sev-high`.
- 카드를 누르면 `highlight([], [row.entity])`.
- 모순 검사 결과(`renderReport`) 아래에 `CHECK.threads`가 비어 있지 않으면 소제목 "이번 원고의 복선"과 "새로 심김"/"회수됨" 항목을 `.attr` 줄로 보여 준다.
- 엔티티 상세(`showEntity`)의 "설정" 목록에서 `thread`/`secret`/`knowledge` 범주를 빼고, `thread`는 "얽힌 복선" 소제목으로 따로 보여 준다.

- [ ] **Step 4: 브라우저 확인**

서버를 띄우고(`run.bat`) 샘플 원고로 구축 → 복선 장부 탭이 열리고 오류 없이 목록 또는 "아직 장부에 적힌 복선이 없습니다."가 보이는지, 1440px과 1024px에서 탭 6개가 잘리지 않는지 확인. 저장소가 Neo4j일 때 장부가 다시 불러와지는지(서버 재시작 후에도) 확인.

- [ ] **Step 5: 평가 원고와 정답지**

`data/sample_threads.md`: 10화, 화당 150~250자, `# N화` 머리말. 아래 여섯 복선을 정해진 회차에 심고 회수한다(본문은 새로 쓴다).

| key | 종류 | 내용 | 심는 화 | 회수 화 | keywords |
|---|---|---|---|---|---|
| letter | 수수께끼 | 발신인 없는 검은 편지 | 1 | 없음 | 편지 |
| seal | 수수께끼 | 사라진 왕실 도장 | 2 | 6 | 도장 |
| sea | 약속 | 봄이 오면 바다를 보여 주겠다는 약속 | 2 | 8 | 바다 |
| ring | 물건 | 금이 간 반지 | 3 | 없음 | 반지 |
| mask | 수수께끼 | 가면 쓴 기사의 정체 | 4 | 9 | 가면 |
| bell | 예고 | "세 번째 종이 울리면 성문이 열린다" | 5 | 없음 | 종 |

`data/thread_cases.json`: `{"threads": [{"key", "keywords", "opened_episode", "resolved_episode"}]}` (위 표 그대로, 회수 없음은 `null`).

`eval/run_threads_eval.py` (`python -m eval.run_threads_eval --runs 3`): 매 실행마다 `MemoryStore(persist=False)`에 `build`로 구축 → `ledger(store, 3)` → 정답 복선마다 "제목+근거에 keyword가 들어간 장부 항목"을 찾아 (a) 찾았는가 (b) 열림/회수 상태가 맞는가를 센다. 어느 정답과도 맞지 않는 항목 수는 "추가로 잡힌 항목"으로 따로 센다(복선 여부가 주관적이라 오탐으로 단정하지 않는다). 결과는 `eval/threads_results.md`에 실행별 값과 평균으로 쓴다.

- [ ] **Step 6: 평가 실행**

Run: `.venv\Scripts\python.exe -m eval.run_threads_eval --runs 3`
Expected: `eval/threads_results.md` 생성. 찾은 복선이 평균 6개 중 4개 미만이면 `THREAD_SYSTEM` 규칙을 한 번 손보고 다시 돌린다(고친 내용을 결과 파일에 적는다).

- [ ] **Step 7: 커밋**

```bash
git add app/main.py static/index.html data/sample_threads.md data/thread_cases.json eval/run_threads_eval.py eval/threads_results.md tests/test_threads.py
git commit -m "feat: 복선 장부 화면과 평가"
```

---

### Task 4: 만약에 모듈 (`app/whatif.py`)

**Files:**
- Create: `app/whatif.py`, `tests/test_whatif.py`

**Interfaces:**
- Consumes: `Fact`, `Scene`, `norm_predicate`, `is_dead_value`, `rules._same_value`, `MOMENTARY_CATEGORIES`, `ANNOTATION_CATEGORIES`.
- Produces:
  - `whatif.XWhatIf(understood: bool, subject: str, predicate: str, object: str, object_is_entity: bool, at_episode: int, at_scene: Optional[int], restated: str)`
  - `whatif.XImpactNote(index: int, breaks: bool, explanation: str)`, `whatif.XImpactNotes(notes: list[XImpactNote], summary: str)`
  - `whatif.hypothetical_fact(w: XWhatIf, store) -> Fact | None`
  - `whatif.find_impacts(h: Fact, store) -> list[dict]`
  - `whatif.analyze(question: str, store, llm) -> dict`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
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
```

(마지막 테스트에서 `FakeLLM`은 `XImpactNotes`를 모르므로 `AssertionError`를 던진다. `analyze`는 그 실패를 삼키고 규칙이 만든 `reason`을 설명으로 쓴다.)

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_whatif.py -q`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: 구현**

`hypothetical_fact`: 이름·별칭으로 주어 엔티티를 찾고 없으면 `None`. `object_is_entity`이고 대상 엔티티를 찾으면 그 id, 못 찾으면 글자 그대로. `Fact("whatif", subj, predicate, obj, is_ent, "status" if 생사 else "attribute", True, True, at_episode, "whatif", at_episode + (at_scene or 0) / 100)`.

`find_impacts` (결정적, LLM 없음). 각 항목: `{"kind", "fact_id", "scene_id", "scene_label", "episode", "evidence", "reason", "breaks"}`. 장면의 이야기 내 시간 순으로 정렬, 최대 60개.
- `사망 후 등장` (`breaks=True`): 가정이 `생사=사망`일 때, `story_time > h.valid_from`이고 회상이 아니며 주어가 등장인물인 장면마다 하나. `fact_id`와 `evidence`는 그 장면의 주어 `위치`/`등장` 사실에서, 없으면 `scene.text[:80]`.
- `값 충돌` (`breaks=True`): 같은 주어·같은 속성(`norm_predicate`), `single_valued`, 순간 사실 아님, `valid_from > h.valid_from`, 값이 다르고(`_same_value` 아님) `is_change`가 아닌 사실마다 하나. (나중의 변화 서술은 정상이므로 제외.)
- `관련 설정` (`breaks=False`): 가정이 사망일 때만. `valid_from > h.valid_from`이고 주어 또는 대상이 그 인물이며, 범주가 순간·주석(`ANNOTATION_CATEGORIES`)·`world_rule`이 아니고 속성이 `생사`가 아닌 사실.

`analyze`:
1. 장면이 없으면 `{"ok": False, "message": "먼저 설정 구축에서 그래프를 만들어 주세요."}`.
2. `llm.structured(WHATIF_SYSTEM, user, XWhatIf, purpose="whatif_parse")`. user에는 질문, 엔티티 이름 목록, 표준 속성 이름(생사, 거주지, 직위, 소속, 나이, 눈색, 머리색), 마지막 회차를 넣는다.
3. `understood`가 거짓이거나 `hypothetical_fact`가 `None`이면 `{"ok": False, "message": "질문을 그래프의 인물·설정과 연결하지 못했습니다. 인물 이름과 회차를 넣어 다시 물어 주세요."}`.
4. `find_impacts`. 항목이 있으면 `llm.structured(IMPACT_SYSTEM, 목록, XImpactNotes, purpose="whatif_explain")`으로 설명을 받고, `관련 설정` 항목의 `breaks`만 LLM 판단을 따른다. 호출이 실패하면 `explanation = reason`, `summary = ""`.
5. 반환: `{"ok": True, "change": {"subject_name", "predicate", "object", "at", "restated"}, "impacts": [...], "by_episode": {str(회차): breaks 개수}, "summary", "fact_ids": [None 아닌 fact_id], "entity"}`. `at`은 `"3화"` 또는 `"3화 #2"`.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `23 passed`

- [ ] **Step 5: 커밋**

```bash
git add app/whatif.py tests/test_whatif.py
git commit -m "feat: 만약에 영향 분석 모듈"
```

---

### Task 5: 만약에 API·화면

**Files:**
- Modify: `app/main.py`, `static/index.html`
- Test: `tests/test_whatif.py`

**Interfaces:**
- Consumes: `whatif.analyze`.
- Produces: `POST /api/whatif {"question": str}` → `analyze` 결과 + `"usage"`. 빈 질문은 400.

- [ ] **Step 1: API 테스트 추가 → 실패 확인 → 구현 → 통과 확인**

```python
def test_whatif_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, store as store_mod
    monkeypatch.setattr(store_mod, "_store", base_store())
    monkeypatch.setattr(main, "get_llm", lambda: FakeLLM([], scripted={XWhatIf: [W("레아", "생사", "사망", 1, 1)]}))
    c = TestClient(main.app)
    assert c.post("/api/whatif", json={"question": "  "}).status_code == 400
    r = c.post("/api/whatif", json={"question": "레아가 1화에 죽었다면?"}).json()
    assert r["ok"] and r["by_episode"] == {"1": 1, "3": 1}
```

(`FakeLLM`에 `usage`와 `reset_usage`가 없으므로, 엔드포인트는 `getattr(llm, "usage", None)`이 있을 때만 사용량을 붙인다.)

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `24 passed`

- [ ] **Step 2: 화면**

- `06 만약에` 탭(`data-t="whatif"`, `#p-whatif`): 안내 문장 "설정을 바꾸기 전에, 이미 쓴 원고에서 어디가 깨지는지 먼저 봅니다.", 입력란(placeholder "예: 카일이 3화에서 죽었다면?"), 버튼 "영향 분석".
- 결과는 `#report`: 제목 "만약에", 건수는 깨지는 항목 수. 그 아래 `change.restated`를 명조 문장으로, `summary`가 있으면 이어서.
- 회차별 개수: 회차마다 한 줄, 고정폭 글꼴로 `5화`와 개수만큼의 막대(`.bar`와 같은 2px 선을 길이로 표현), 숫자.
- 항목 카드: 머리줄에 `№`, 종류(`사망 후 등장`·`값 충돌`은 `.tag.high`, `관련 설정`은 기본), 장면 라벨. `.quote`에 근거 원문, 본문에 설명. `breaks`가 거짓인 항목은 "깨지지 않을 수 있음" 소제목 아래로 모은다.
- 결과가 오면 `highlight(r.fact_ids, [r.entity])`, 카드를 누르면 그 항목 하나만 강조.
- `ok`가 거짓이면 `message`를 `.msg`에 보여 준다.

- [ ] **Step 3: 브라우저 확인**

샘플 원고 그래프에서 "카일이 3화에서 죽었다면?"을 물어 4화 장면들이 목록에 나오고 그래프에서 빨갛게 표시되는지 확인. 없는 인물로 물었을 때 안내 문구가 나오는지 확인.

- [ ] **Step 4: 커밋**

```bash
git add app/main.py static/index.html tests/test_whatif.py
git commit -m "feat: 만약에 화면"
```

---

### Task 6: 앎 모듈 (`app/knowledge.py`)

**Files:**
- Create: `app/knowledge.py`, `tests/test_knowledge.py`
- Modify: `app/config.py`

**Interfaces:**
- Consumes: `threads.find_entity`(인물 찾기, 못 찾으면 그 항목을 버린다), `threads.resolve_entity`(비밀의 `about`에만 사용), `rules.signature`, `Conflict`, `Fact`, `new_id`.
- Produces:
  - `config.KNOWLEDGE_ENABLED: bool`
  - `knowledge.XNewSecret(statement: str, about: str, known_by: list[str], evidence: str)`
  - `knowledge.XKnowledgeEvent(secret_id: str, character: str, evidence: str, certain: bool)`
  - `knowledge.XKnowledgeScan(new_secrets: list[XNewSecret], learns: list[XKnowledgeEvent], uses: list[XKnowledgeEvent])`
  - `knowledge.KnowledgeDelta(new_secrets: list[Fact], learned: list[Fact], conflicts: list[Conflict])` (dataclass)
  - `knowledge.secrets(store) -> list[Fact]` — `category == "secret"`, `not intended`, `(valid_from, id)` 순
  - `knowledge.knowers(secret_id: str, store, at: float) -> set[str]` — `category == "knowledge"`, `object == secret_id`, `valid_from <= at`인 사실의 주어
  - `knowledge.scan_scene(raw, scene, store, llm) -> KnowledgeDelta`
  - 사실 형태: 비밀 = `(about 엔티티, "비밀", 문장, category="secret")`, 앎 = `(인물, "앎", 비밀 사실 id, category="knowledge", object_is_entity=False)`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from app.adapters import parse
from app.knowledge import XKnowledgeEvent, XKnowledgeScan, XNewSecret, knowers, scan_scene, secrets
from tests.test_core import BASE, FakeLLM, base_store, names
from tests.test_threads import _scene


def K(new=(), learns=(), uses=()):
    return XKnowledgeScan(new_secrets=list(new), learns=list(learns), uses=list(uses))


SPY = XNewSecret(statement="카일은 적국의 첩자다", about="카일", known_by=["카일"], evidence="카일만 아는 사실이었다")
ev = lambda sid, who, certain=True: XKnowledgeEvent(secret_id=sid, character=who, evidence=f"{who}: 첩자 얘기", certain=certain)


def _with_secret():
    st, raws = base_store(), parse(BASE)
    d = scan_scene(raws[0], _scene(st, 1, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(new=[SPY])]}))
    return st, raws, d.new_secrets[0]


def test_secret_and_initial_knowers():
    st, _, s = _with_secret()
    n = names(st)
    assert (s.category, s.predicate, s.object, s.subject) == ("secret", "비밀", "카일은 적국의 첩자다", n["카일"])
    assert knowers(s.id, st, 1.01) == {n["카일"]} and [x.id for x in secrets(st)] == [s.id]


def test_use_without_knowing_is_conflict_but_learning_first_is_not():
    st, raws, s = _with_secret()
    n = names(st)
    d = scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]}))
    c = d.conflicts[0]
    assert (c.type, c.source, c.entity, c.existing_fact_ids, c.new_evidence) == ("앎의 모순", "rule", n["레아"], [s.id], "레아: 첩자 얘기")
    assert "카일은 적국의 첩자다" in c.explanation and c.signature
    d = scan_scene(raws[3], _scene(st, 3, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(learns=[ev("K1", "레아")], uses=[ev("K1", "레아")])]}))
    assert d.conflicts == [] and n["레아"] in knowers(s.id, st, 3.01) and n["레아"] not in knowers(s.id, st, 1.02)


def test_uncertain_unknown_id_knower_and_flashback_make_no_conflict():
    st, raws, s = _with_secret()
    scan = K(uses=[ev("K1", "레아", certain=False), ev("K9", "레아"), ev("K1", "카일"), ev("K1", "없는사람")])
    assert scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [scan]})).conflicts == []
    sc = _scene(st, 3, 1)
    sc.is_flashback = True
    assert scan_scene(raws[3], sc, st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]})).conflicts == []


def test_later_learning_is_named_in_explanation():
    st, raws, s = _with_secret()
    scan_scene(raws[3], _scene(st, 3, 1), st, FakeLLM([], scripted={XKnowledgeScan: [K(learns=[ev("K1", "레아")])]}))
    d = scan_scene(raws[1], _scene(st, 1, 2), st, FakeLLM([], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]}))
    assert "3화" in d.conflicts[0].explanation
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_knowledge.py -q`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: 구현**

`scan_scene` 규칙:
- 프롬프트에 알려진 비밀을 `secrets` 순서대로 `K1, K2, …`로 넣고, 비밀마다 지금 시점(`scene.story_time`)에 아는 인물 이름을 함께 넣는다.
- 처리 순서는 `new_secrets` → `learns` → `uses`. 같은 장면에서 알게 된 뒤 쓰는 것은 모순이 아니다.
- 인물 이름(`known_by`, `character`)은 `threads.find_entity`로만 찾는다. 다른 인물로 대신 채우면 엉뚱한 사람의 모순이 되므로 대체하지 않는다.
- `new_secrets`: `about`은 `threads.resolve_entity`, `None`이면 건너뜀. 같은 문장(`norm_text`)의 비밀이 있으면 건너뜀. `known_by` 중 엔티티로 찾아지는 인물마다 앎 사실을 만든다.
- `learns`: 번호가 없거나 인물을 못 찾으면 무시. 이미 아는 인물이면 무시. `valid_from = scene.story_time`.
- `uses`: `certain`이 거짓, 번호 없음, 인물 못 찾음, 회상 장면, 비밀이 `intended`인 경우는 무시. 인물이 `knowers(secret, store, scene.story_time)`에 없으면 `Conflict(new_id("c"), "앎의 모순", "rule", "중간", 인물 id, [], [비밀 id], use.evidence, 설명, signature=signature("앎의 모순", 인물 id, [비밀 id], use.evidence))`.
- 설명 문구: 나중에 알게 되는 사실이 있으면 `"{이름}은(는) '{비밀}'을(를) {N}화에서야 알게 됩니다. 이 장면은 그보다 앞인데 이미 아는 것처럼 말합니다."`, 없으면 `"{이름}이(가) '{비밀}'을(를) 알게 된 장면이 없습니다. 그런데 이 장면에서 아는 것처럼 말합니다."`.
- `store.intended_signatures()`에 있는 signature의 모순은 뺀다.

`KNOWLEDGE_SYSTEM`에 그대로 넣을 규칙:
```
- 비밀은 본문이 "숨겨져 있다"거나 "특정 인물만 안다"고 밝힌 정보만이다. 모두가 아는 사실, 독자만 아는 서술은 넣지 않는다.
- known_by 에는 본문이 그 정보를 안다고 밝힌 인물만 넣는다. 그 장면에 함께 있었다는 이유만으로 넣지 않는다.
- learns 는 인물이 그 비밀을 이 장면에서 목격하거나 전해 들어 알게 되었을 때.
- uses 는 그 비밀을 알아야만 할 수 있는 말이나 행동을 했을 때만. 짐작, 의심, 우연한 일치는 certain=false.
- 확신이 없으면 넣지 않는다. 없으면 빈 배열.
```

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `28 passed`

- [ ] **Step 5: 커밋**

```bash
git add app/knowledge.py app/config.py tests/test_knowledge.py
git commit -m "feat: 인물별 앎 추적 모듈"
```

---

### Task 7: 구축·검사·화면에 앎 연결

**Files:**
- Modify: `app/pipeline.py`, `static/index.html`
- Test: `tests/test_knowledge.py`

**Interfaces:**
- Consumes: `knowledge.scan_scene`, `KnowledgeDelta`, `config.KNOWLEDGE_ENABLED`.
- Produces: `check`의 `rep["conflicts"]`에 `앎의 모순`이 섞여 나온다. `build`는 비밀과 앎을 저장하고 모순은 버린다.

- [ ] **Step 1: 실패하는 테스트 추가**

```python
from app.pipeline import check, mark_intended
from tests.test_core import E, X


def test_check_reports_knowledge_conflict_and_intended_hides_it():
    st, _, s = _with_secret()
    def run():
        llm = FakeLLM([X(["레아"], ents=[E("레아")])], scripted={XKnowledgeScan: [K(uses=[ev("K1", "레아")])]})
        return check("레아가 첩자 이야기를 꺼냈다.", "novel", st, llm, 4)
    rep, ov = run()
    assert [c.type for c in rep["conflicts"]] == ["앎의 모순"]
    mark_intended(ov, st, rep["conflicts"][0])
    assert run()[0]["conflicts"] == []


def test_knowledge_scan_failure_does_not_break_check():
    class Boom(FakeLLM):
        def structured(self, system, user, schema, purpose="", model=None, retries=0):
            if schema is XKnowledgeScan:
                raise RuntimeError("timeout")
            return super().structured(system, user, schema, purpose, model, retries)
    st = base_store()
    rep, _ = check("카일이 웃었다.", "novel", st, Boom([X(["카일"], loc="왕궁", ents=[E("카일")])]), 4)
    assert [c.type for c in rep["conflicts"]] == ["사망 후 등장"]
```

- [ ] **Step 2: 실패 확인 → `pipeline.py` 수정 → 통과 확인**

`build`와 `check`의 장면 루프에서 복선 호출 다음에, `config.KNOWLEDGE_ENABLED`이면 `knowledge.scan_scene`을 `try/except`로 감싸 부른다. `check`는 `delta.conflicts`를 그 장면의 `detect` 결과 뒤에 붙인다.

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `30 passed`

- [ ] **Step 3: 화면**

- 엔티티 상세에 소제목 "아는 비밀": 그 인물이 주어인 `knowledge` 사실마다 비밀 문장(대상 id로 사실을 찾아 `object` 표시)과 알게 된 장면. 회차 슬라이더 기준(`episode <= n`)으로 거른다.
- 교정 메모 카드는 그대로 쓰되, `앎의 모순` 카드의 기존 사실 인용 머리말을 "비밀"로 표시한다.
- 범례·그래프는 바꾸지 않는다.

- [ ] **Step 4: 커밋**

```bash
git add app/pipeline.py static/index.html tests/test_knowledge.py
git commit -m "feat: 모순 검사에 앎의 모순 추가"
```

---

### Task 8: 앎 평가와 출시 판단

**Files:**
- Create: `data/sample_secrets.md`, `data/knowledge_cases.json`
- Modify: `eval/run_eval.py`, `app/models.py`(`XBaselineConflict.type`), `app/config.py`, `.env.example`

**Interfaces:**
- Produces: `python -m eval.run_eval --manuscript <path> --cases <path> --graph <path> --out <이름>` — 모두 선택 인자이고 기본값은 지금의 동작(`data/sample_manuscript.md`, `data/test_cases.json`, `eval/eval_graph.json`, `results`).

- [ ] **Step 1: `run_eval.py`에 인자 4개 추가, 기준선 유형에 `앎의 모순` 추가**

기준선 프롬프트의 유형 목록과 `XBaselineConflict.type`에 `"앎의 모순"`을 더하고, 프롬프트에 한 줄 추가: `- 앎의 모순: 인물이 아직 알 수 없는 비밀을 아는 것처럼 말하거나 행동함`.

- [ ] **Step 2: 평가 원고와 장면**

`data/sample_secrets.md`: 6화, 화당 150~250자. 두 비밀을 정해진 대로 넣는다(본문은 새로 쓴다).

| 비밀 | 처음부터 아는 인물 | 알게 되는 인물과 회차 |
|---|---|---|
| 미라는 적국의 첩자다 | 미라 | 카일 3화, 레아 5화 |
| 왕의 검은 가짜다 | 에드릭 왕 | 레아 4화 |

`data/knowledge_cases.json` (`episode: 7`, 형식은 `data/test_cases.json`과 같고 모두 `"set": "held_out"`):

| id | 정답 | 장면 |
|---|---|---|
| K1 | 앎의 모순 | 에드릭 왕이 미라가 첩자라는 걸 아는 듯 미라를 추궁한다 |
| K2 | 앎의 모순 | 미라가 왕의 검이 가짜라고 말한다 |
| K3 | 앎의 모순 | 병사 한스가 미라의 정체를 빌미로 협박한다 |
| K4 | 없음 | 레아가 미라의 정체를 두고 고민한다 (5화에 알게 됨) |
| K5 | 없음 | 카일이 미라를 경계하라고 귀띔한다 (3화에 알게 됨) |
| K6 | 없음 | 에드릭 왕이 검이 가짜임을 떠올린다 |
| K7 | 없음 | 미라가 왕에게 처음으로 정체를 고백하고, 왕이 놀란다 |

- [ ] **Step 3: 평가 실행**

Run: `.venv\Scripts\python.exe -m eval.run_eval --manuscript data/sample_secrets.md --cases data/knowledge_cases.json --graph eval/knowledge_graph.json --out knowledge_results --rebuild`
Expected: `eval/knowledge_results.md`에 제안 방식과 기준선의 Precision·Recall·F1(3회 평균)이 나온다.

- [ ] **Step 4: 출시 판단**

제안 방식의 Precision 평균이 0.7 이상이면 그대로 둔다. 미만이면 `KNOWLEDGE_SYSTEM` 규칙을 한 번 손보고 다시 돌린다. 그래도 미만이면 `KNOWLEDGE_ENABLED` 기본값을 `"0"`으로 바꾸고, 화면의 `앎의 모순` 카드에 "실험 기능" 라벨을 붙이고, 결과 수치를 README에 그대로 적는다.

- [ ] **Step 5: 기존 평가가 흔들리지 않았는지 확인**

Run: `.venv\Scripts\python.exe -m eval.run_eval --rebuild`
Expected: `eval/results.md`의 "튜닝에 쓰지 않은 장면만" 표에서 제안 방식 F1 평균이 0.84 이상(11/16 측정 범위 0.84~0.95의 하한). 내려갔다면 `detect`의 서브그래프 필터(Task 2)와 기준선 유형 추가의 영향을 확인한다.

- [ ] **Step 6: 커밋**

```bash
git add data/sample_secrets.md data/knowledge_cases.json eval/ app/models.py app/config.py .env.example
git commit -m "test: 앎의 모순 평가와 출시 판단"
```

---

### Task 9 (선택): 시간축 3D 보기

시간이 모자라면 이 과제를 통째로 건너뛴다. 기본 화면은 2D 그대로다.

**Files:**
- Create: `static/timeline3d.js`, `static/vendor/3d-force-graph.min.js`
- Modify: `static/index.html`

**Interfaces:**
- Consumes: `GET /api/graph`, `GET /api/threads`.
- Produces: `window.buildTimeline(G, ledger) -> {nodes: [{id, name, type, episode, fy}], links: [{source, target, kind}]}` — `kind`는 `"life"`, `"relation"`, `"thread-open"`, `"thread-resolved"`.

- [ ] **Step 1: 라이브러리 파일 받기**

`3d-force-graph`(MIT, three.js 포함 번들)를 `static/vendor/`에 둔다. 인터넷에서 파일을 받는 일이므로 사용자에게 파일 이름·출처·크기를 말하고 확인을 받은 뒤 받는다. 라이선스 파일도 함께 둔다.

- [ ] **Step 2: `buildTimeline` 구현 (순수 함수)**

- 노드: 엔티티가 등장하거나 사실이 생긴 회차마다 `(엔티티, 회차)` 하나. `fy = 회차 * 40`(위로 갈수록 나중 회차).
- `life` 간선: 같은 엔티티의 이웃한 회차 노드를 잇는다. 사망한 회차에서 끊는다.
- `relation` 간선: 같은 회차의 인물 사이 관계 사실.
- 복선: 심은 회차의 주어 노드에서 시작해, 회수된 것은 회수 회차까지(`thread-resolved`, 먹색), 열린 것은 마지막 회차까지(`thread-open`, 빨간 펜 색) 올라가는 선.

- [ ] **Step 3: 화면 연결**

그래프 도구 줄에 "시간축 3D" 버튼. 누르면 `#cy` 위에 3D 보기를 덮고, 다시 누르면 2D로 돌아온다. `document.createElement("canvas").getContext("webgl")`이 없으면 버튼을 숨긴다. 배경은 `--paper`, 노드는 먹색, 층마다 회차 번호 라벨.

- [ ] **Step 4: 브라우저 확인**

샘플 원고에서 카일의 선이 5화 층에서 끊기는지, `data/sample_threads.md`로 구축했을 때 회수되지 않은 복선 3개가 마지막 층까지 빨간 선으로 올라가는지 확인.

- [ ] **Step 5: 커밋**

```bash
git add static/timeline3d.js static/vendor/ static/index.html
git commit -m "feat: 시간축 3D 보기"
```

---

### Task 10: 문서와 최종 점검

**Files:**
- Modify: `README.md`, `.env.example`

- [ ] **Step 1: README 갱신**

기능 목록에 복선 장부·만약에·앎의 모순 추가, 설정 키 3개 설명, 장면당 LLM 호출이 최대 3회로 늘어난다는 점, 평가 명령 3개와 결과 파일(`eval/results.md`, `eval/threads_results.md`, `eval/knowledge_results.md`, `eval/scale_results.md`)의 실제 수치, 한계(복선 여부는 주관적이라 "추가로 잡힌 항목"을 오탐으로 세지 않았다는 점, 앎 추적은 명시된 비밀만 다룬다는 점, Ink 변수 미지원).

- [ ] **Step 2: 전체 테스트**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: `30 passed`

- [ ] **Step 3: 실제 API로 끝에서 끝까지 확인**

Neo4j 저장소로 서버를 띄우고 순서대로 확인한다: 샘플 원고 구축 → 모순 검사(샘플 새 원고) → 질의응답 한 건 → 분기 검증(샘플) → 복선 장부 → 만약에("카일이 3화에서 죽었다면?"). 브라우저 콘솔 오류가 없어야 한다. `THREADS_ENABLED=0`, `KNOWLEDGE_ENABLED=0`으로 서버를 다시 띄워 구축과 검사가 그대로 되는지도 확인한다.

- [ ] **Step 4: 커밋**

```bash
git add README.md .env.example
git commit -m "docs: 11/24 제출본 README"
```
