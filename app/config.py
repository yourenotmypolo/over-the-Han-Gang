"""환경 설정. .env 파일에서 읽는다."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# 추출/판정/질의응답에 쓰는 모델. 계정에서 쓸 수 있는 모델로 바꿔도 된다.
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-5.4-mini")
# 기준선(원고 전체 입력) 실험에 쓰는 모델. 공정한 비교를 위해 기본값은 같은 모델.
BASELINE_MODEL = os.getenv("BASELINE_MODEL", LLM_MODEL)
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")

# 비용 계산용 단가 (USD / 100만 토큰). 사용하는 모델의 공식 가격으로 채운다.
PRICE_INPUT_PER_M = float(os.getenv("PRICE_INPUT_PER_M", "0") or 0)
PRICE_OUTPUT_PER_M = float(os.getenv("PRICE_OUTPUT_PER_M", "0") or 0)

NEO4J_URI = os.getenv("NEO4J_URI", "")
NEO4J_USER = os.getenv("NEO4J_USERNAME", os.getenv("NEO4J_USER", "neo4j"))
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")

# 복선 장부: 장면마다 복선 추출 호출을 한 번 더 한다. 0 이면 끈다.
THREADS_ENABLED = os.getenv("THREADS_ENABLED", "1") != "0"
# 이만큼 회차가 지나도록 언급되지 않은 열린 복선은 '잠듦'으로 표시
THREAD_DORMANT_EPISODES = int(os.getenv("THREAD_DORMANT_EPISODES", "20") or 20)

# 인물별 앎 추적: 장면마다 비밀·앎 추출 호출을 한 번 더 한다. 0 이면 끈다.
KNOWLEDGE_ENABLED = os.getenv("KNOWLEDGE_ENABLED", "1") != "0"

# 엔티티 병합 1단계(임베딩) 후보 임계값
ER_SIM_THRESHOLD = float(os.getenv("ER_SIM_THRESHOLD", "0.55"))

DATA_DIR = ROOT / "data"
STATE_FILE = DATA_DIR / "state.json"
