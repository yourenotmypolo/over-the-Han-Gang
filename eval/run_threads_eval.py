"""복선 장부 평가: 복선을 심어 둔 원고로 장부를 만들고 정답지와 비교한다.

실행 (프로젝트 폴더에서):
    python -m eval.run_threads_eval --runs 3
결과: eval/threads_results.md, eval/threads_results.json

- 찾음: 정답 복선의 keyword 가 장부 항목의 제목이나 근거 원문에 들어 있음
- 상태 일치: 찾은 항목의 열림/회수 상태와 회수 회차가 정답과 같음
- 추가로 잡힌 항목: 어느 정답과도 맞지 않는 장부 항목. 무엇이 복선인가는 주관적이라 오탐으로 단정하지 않고 따로 센다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app import config
from app.llm import LLM
from app.pipeline import build
from app.store import MemoryStore
from app.threads import ledger

HERE = Path(__file__).resolve().parent


def score(rows: list[dict], truth: list[dict]) -> dict:
    used, per = set(), []
    for t in truth:
        hit = next((r for r in rows if r["id"] not in used
                    and any(k in r["title"] or k in r["evidence"] for k in t["keywords"])), None)
        if hit:
            used.add(hit["id"])
        want = "resolved" if t["resolved_episode"] else "open"
        ok = bool(hit) and hit["status"] == want and (want == "open" or hit["resolved_episode"] == t["resolved_episode"])
        per.append({"key": t["key"], "found": bool(hit), "state_ok": ok,
                    "got": None if not hit else {"title": hit["title"], "status": hit["status"],
                                                 "opened": hit["opened_episode"], "resolved": hit["resolved_episode"]}})
    extra = [r["title"] for r in rows if r["id"] not in used]
    return {"found": sum(p["found"] for p in per), "state_ok": sum(p["state_ok"] for p in per),
            "extra": len(extra), "extra_titles": extra, "per": per}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    text = (config.DATA_DIR / "sample_threads.md").read_text(encoding="utf-8")
    spec = json.loads((config.DATA_DIR / "thread_cases.json").read_text(encoding="utf-8"))
    truth = spec["threads"]

    runs = []
    for i in range(args.runs):
        store = MemoryStore(persist=False)
        store.clear_meta = lambda: None
        store.intended_signatures = lambda: set()
        llm = LLM()
        build(text, "novel", store, llm, reset=True)
        rows = ledger(store, spec["dormant_after"])["threads"]
        s = score(rows, truth)
        s["usage"] = llm.usage.by_purpose.get("threads", {})
        runs.append(s)
        print(f"{i + 1}회차: 찾음 {s['found']}/{len(truth)}, 상태 일치 {s['state_ok']}/{len(truth)}, 추가 {s['extra']}")
    (HERE / "threads_results.json").write_text(json.dumps({"truth": truth, "runs": runs}, ensure_ascii=False, indent=1),
                                               encoding="utf-8")

    n, k = len(truth), len(runs)
    avg = lambda key: sum(r[key] for r in runs) / k
    md = ["# 복선 장부 평가\n",
          f"- 모델: {config.LLM_MODEL}, 원고: data/sample_threads.md (10화), 심은 복선 {n}개 (회수 3, 미회수 3), {k}회 실행",
          "- 찾음: 정답 복선이 장부에 있음 / 상태 일치: 열림·회수 상태와 회수 회차까지 맞음",
          "- 추가로 잡힌 항목: 정답지에 없는 장부 항목. 복선 여부가 주관적이라 오탐으로 단정하지 않는다.\n",
          "| 실행 | 찾음 | 상태 일치 | 추가로 잡힌 항목 | 복선 추출 입력 토큰 |", "|---|---|---|---|---|"]
    for i, r in enumerate(runs, 1):
        md.append(f"| {i} | {r['found']}/{n} | {r['state_ok']}/{n} | {r['extra']} | {r['usage'].get('input_tokens', 0):,} |")
    md.append(f"| 평균 | {avg('found'):.1f}/{n} | {avg('state_ok'):.1f}/{n} | {avg('extra'):.1f} | |")
    md.append("\n## 복선별 결과 (찾은 횟수 / 상태까지 맞은 횟수)\n\n| 복선 | 종류 | 심은 화 | 회수 화 | 찾음 | 상태 일치 |\n|---|---|---|---|---|---|")
    for j, t in enumerate(truth):
        md.append(f"| {t['key']} | {t['kind']} | {t['opened_episode']} | {t['resolved_episode'] or '-'} | "
                  f"{sum(r['per'][j]['found'] for r in runs)}/{k} | {sum(r['per'][j]['state_ok'] for r in runs)}/{k} |")
    md.append("\n## 추가로 잡힌 항목\n")
    for i, r in enumerate(runs, 1):
        md.append(f"- {i}회차: " + (", ".join(r["extra_titles"]) or "없음"))
    (HERE / "threads_results.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
