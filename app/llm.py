"""OpenAI 호출 래퍼: 구조화 출력, 임베딩, 토큰 사용량 집계."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Type, TypeVar

from pydantic import BaseModel

from . import config

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    by_purpose: dict = field(default_factory=dict)

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * config.PRICE_INPUT_PER_M + self.output_tokens * config.PRICE_OUTPUT_PER_M) / 1e6

    def to_dict(self) -> dict:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "seconds": round(self.seconds, 2),
            "cost_usd": round(self.cost_usd, 5),
            "by_purpose": self.by_purpose,
        }


class LLM:
    def __init__(self, model: str | None = None):
        if not config.OPENAI_API_KEY:
            raise RuntimeError(".env 파일에 OPENAI_API_KEY 를 넣어 주세요.")
        from openai import OpenAI

        self.client = OpenAI(api_key=config.OPENAI_API_KEY)
        self.model = model or config.LLM_MODEL
        self.usage = Usage()
        self._lock = threading.Lock()

    def reset_usage(self) -> None:
        self.usage = Usage()

    def _record(self, purpose: str, resp, dt: float) -> None:
        u = getattr(resp, "usage", None)
        it = getattr(u, "prompt_tokens", None) or getattr(u, "input_tokens", 0) or 0
        ot = getattr(u, "completion_tokens", None) or getattr(u, "output_tokens", 0) or 0
        with self._lock:
            self.usage.calls += 1
            self.usage.input_tokens += it
            self.usage.output_tokens += ot
            self.usage.seconds += dt
            p = self.usage.by_purpose.setdefault(purpose, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
            p["calls"] += 1
            p["input_tokens"] += it
            p["output_tokens"] += ot

    def structured(self, system: str, user: str, schema: Type[T], purpose: str = "llm",
                   model: str | None = None, retries: int = 2) -> T:
        last_err = None
        for attempt in range(retries + 1):
            t0 = time.time()
            try:
                resp = self.client.chat.completions.parse(
                    model=model or self.model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    response_format=schema,
                )
                self._record(purpose, resp, time.time() - t0)
                msg = resp.choices[0].message
                if msg.parsed is None:
                    raise RuntimeError(f"구조화 출력 실패: {getattr(msg, 'refusal', None)}")
                return msg.parsed
            except Exception as e:  # 네트워크/레이트리밋 재시도
                last_err = e
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM 호출 실패({purpose}): {last_err}")

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        t0 = time.time()
        resp = self.client.embeddings.create(model=config.EMBED_MODEL, input=texts)
        dt = time.time() - t0
        with self._lock:
            self.usage.calls += 1
            self.usage.input_tokens += getattr(resp.usage, "prompt_tokens", 0) or 0
            self.usage.seconds += dt
            p = self.usage.by_purpose.setdefault("embedding", {"calls": 0, "input_tokens": 0, "output_tokens": 0})
            p["calls"] += 1
            p["input_tokens"] += getattr(resp.usage, "prompt_tokens", 0) or 0
        return [d.embedding for d in resp.data]


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        _llm = LLM()
    return _llm
