# Over the Han-Gang

원고에서 설정을 추출해 **시간축 지식 그래프**를 만들고, **규칙 기반 검사 + LLM 판정**으로 설정 모순을 찾는 GraphRAG 도구.

## 실행 (Windows)

Python 3.10 이상이 필요하다. 없으면 `winget install -e --id Python.Python.3.12` 로 설치한 뒤 새 터미널을 연다.

- `setup.bat` : 가상환경(.venv) 생성 + 패키지 설치 + .env 생성 (처음 한 번)
- `run.bat`   : 서버 실행 + 브라우저 열기

직접 실행하려면:

```powershell
cd C:\workspace\MyAct\over-the-Han-Gang
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # 메모장으로 .env 를 열어 OPENAI_API_KEY (와 Neo4j 정보) 입력
python -m uvicorn app.main:app --reload
```

브라우저에서 http://127.0.0.1:8000 을 연다.

1. **① 설정 구축** → `샘플 원고` → `그래프 구축` (1~6화, 1~2분)
2. **② 모순 검사** → `샘플 새 원고` → `모순 검사` → 리포트 카드를 누르면 그래프에서 충돌 지점이 빨갛게 표시됨
3. **③ 질의응답** → "레아가 검술을 배운 게 몇 화야?"
4. 하단 **회차 슬라이더**로 몇 화 시점의 설정인지 바꿔 보기 (카일은 5화부터 사망 표시, 레아 거처는 4화에서 바뀜)

`.env` 에 `NEO4J_URI` 가 없거나 연결에 실패하면 같은 구조의 파일 저장소(`data/graph_memory.json`)로 자동 전환된다. 상단 상태 표시줄에서 어느 저장소를 쓰는지 확인할 수 있다.

### 성능 검증 / 테스트

```powershell
python -m eval.run_eval      # eval/results.md 에 Precision·Recall·시간·토큰 비교표 생성 (30개 장면 × 3회 평균)
python -m eval.run_scale "원고.txt" --sizes 5,10,20,40   # 분량 확장 실험: eval/scale_results.md
python -m pytest -q          # LLM 없이 규칙·시간축 로직 단위 테스트
```

## 구조

```
app/
  adapters.py   매체별 어댑터 (소설: "# 1화" / "***", 대본: "S#1.") → 회차·장면 단위 청킹
  models.py     Entity / Scene / Fact / Conflict, LLM 구조화 출력 스키마
  pipeline.py   기능 1: 추출 → 2단계 엔티티 병합 → 시간축 그래프 반영
                기능 2: 규칙 검사 → 서브그래프 검색(GraphRAG) → LLM 판정
  rules.py      규칙 3종: 단일값 속성 충돌 / 사망 후 등장 / 동시 위치 충돌
  overlay.py    검사용 임시 레이어 (검사는 그래프를 바꾸지 않고, '반영'을 눌러야 저장)
  qa.py         기능 3: 그래프 기반 질의응답 (다중 홉 탐색 + 근거 인용)
  store.py      Neo4jStore / MemoryStore
  branching.py  기능 4: Ink 파서 + 도달 가능성 검사
  llm.py        OpenAI Structured Outputs, 임베딩, 토큰 사용량 집계
  main.py       FastAPI
static/index.html   Cytoscape.js 그래프, 회차 슬라이더, 모순 리포트
data/               샘플 원고, 검사용 새 원고, 평가용 테스트 케이스(정답지)
eval/run_eval.py    제안 방식 vs 기준선(원고 전체 입력) 비교
eval/run_scale.py   원고 분량에 따른 검사 1회 토큰·시간 비교
```

## 핵심 설계

**이중 시간축**
- 서술 순서: `episode`, `scene_no` (몇 화 몇 번째 장면에 나왔는가)
- 이야기 내 시간: `story_time` = 회차 + 장면/100. 회상 장면은 LLM이 판단한 과거 시점(이전 회차 번호, 없으면 0)
- 모든 사실은 `valid_from ~ valid_to` 를 가진다. "이사했다", "열여덟이 되었다", "죽었다"처럼 **변화가 서술되면** 이전 값의 `valid_to` 를 닫는다(변화). 변화 서술 없이 값이 달라지면 **모순**이다.
- 장소·사건은 그 장면에서만 유효한 순간 사실, 회상 속 사실은 그 과거 시점에서만 유효.

**엔티티 병합 (2단계)**
1. 이름·별칭 일치 (추출 프롬프트에 기존 엔티티 목록을 주어 대표 이름을 재사용하게 함)
2. 일치하지 않으면 임베딩 유사도로 후보 3개 → LLM이 장면 문맥으로 동일 여부 최종 판정

**하이브리드 판정**
- 1차 규칙: 그래프의 시간 정보만으로 판정 (LLM 비용 0, 결정적)
- 2차 LLM: 새 장면의 엔티티와 연결된 서브그래프(1홉 + 세계관 규칙)만 넣어 관계 불일치·세계관 규칙 위반·성격 급변을 판정하고, 규칙 결과에는 수정 제안을 붙인다
- "의도됨" 표시 → 이후 같은 충돌은 제외, 해당 사실은 `intended` 로 저장되어 다른 검사에서도 제외

## 범위

기능 1~3은 계획서대로 구현했다. **기능 4(분기 시나리오 경로 검증)는 최소 버전**이다 (`app/branching.py`, 화면의 ④ 분기 검증 탭).

- 구현: Ink 부분집합(knot, stitch, 선택지, gather, divert) 파싱 → 노드별 사실 추출(기능 1과 같은 엔진) → 사망 후 등장·단일값 속성 충돌이 한 플레이 경로에서 순서대로 도달 가능한지 검사 → 재현 선택지 순서 출력, 서로 다른 루트의 충돌은 제외 목록으로 표시
- 확장 계획: Ink 변수·조건식 해석, Twine·Yarn Spinner 어댑터, 분기 그래프 시각화, 분기 검증에서의 LLM 2차 판정(관계·세계관 규칙)
