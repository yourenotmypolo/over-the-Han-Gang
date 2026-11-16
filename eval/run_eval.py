"""성능 검증: 모순 삽입 테스트 원고로 탐지율(Recall)·정확도(Precision)를 측정하고,
원고 전체를 LLM 에 넣는 기준선과 정확도·처리 시간·토큰(비용)을 비교한다.

실행 (프로젝트 폴더에서):
    python -m eval.run_eval              # 그래프가 없으면 구축 후 평가
    python -m eval.run_eval --rebuild    # 그래프를 다시 구축
    python -m eval.run_eval --runs 5     # 반복 횟수 (기본 3회, 평균과 범위를 보고)
결과: eval/results.md, eval/results.json
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import config
from app.llm import LLM
from app.models import XBaseline
from app.pipeline import build, check
from app.store import MemoryStore

HERE = Path(__file__).resolve().parent
BASELINE_SYSTEM = """너는 연재물 설정 검수 편집자다. [기존 원고 전체]와 [새 장면]을 읽고, 새 장면이 기존 설정과 모순되는 부분을 모두 찾는다.
- 유형: 단일값 속성 충돌, 사망 후 등장, 동시 위치 충돌, 관계 불일치, 세계관 규칙 위반, 성격·행동 급변, 앎의 모순, 기타
- 앎의 모순: 인물이 아직 알 수 없는 비밀을 아는 것처럼 말하거나 행동함
- 본문에 설명된 변화(이사, 성장, 새로 배움)나 회상 장면, 단순 언급은 모순이 아니다.
- 확신이 없는 사소한 차이는 보고하지 않는다. 모순이 없으면 빈 배열."""


def metrics(rows: list[dict], key: str) -> dict:
    tp = fp = fn = tn = typed = 0
    for r in rows:
        pred = r[key]
        pos = bool(pred)
        if r["expected"] and pos:
            tp += 1
            typed += r["expected"] in pred
        elif r["expected"] and not pos:
            fn += 1
        elif not r["expected"] and pos:
            fp += 1
        else:
            tn += 1
    p = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * rc / (p + rc) if p + rc else 0.0
    return {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "precision": round(p, 3), "recall": round(rc, 3),
            "f1": round(f1, 3), "type_match": f"{typed}/{tp}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--runs", type=int, default=3, help="반복 실행 횟수 (평균과 범위를 보고)")
    ap.add_argument("--manuscript", default=str(config.DATA_DIR / "sample_manuscript.md"), help="기존 원고")
    ap.add_argument("--cases", default=str(config.DATA_DIR / "test_cases.json"), help="검사할 장면과 정답")
    ap.add_argument("--graph", default=str(HERE / "eval_graph.json"), help="구축한 그래프를 저장할 파일")
    ap.add_argument("--out", default="results", help="결과 파일 이름 (eval/<out>.md, eval/<out>.json)")
    args = ap.parse_args()

    manuscript = Path(args.manuscript).read_text(encoding="utf-8")
    spec = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    store = MemoryStore(path=Path(args.graph))
    info_path = HERE / ("build_info.json" if args.out == "results" else f"{args.out}_build_info.json")
    store.clear_meta = lambda: None          # 데모용 '의도됨' 목록을 건드리지 않음
    store.intended_signatures = lambda: set()

    build_info = None
    if args.rebuild or not store.facts():
        print("그래프 구축 중…")
        llm = LLM()
        build_info = build(manuscript, "novel", store, llm, reset=True,
                           progress=lambda m, p: print(f"  {m}"))
        build_info["usage"] = llm.usage.to_dict()
        info_path.write_text(json.dumps(build_info, ensure_ascii=False, indent=1), encoding="utf-8")
    elif info_path.exists():
        build_info = json.loads(info_path.read_text(encoding="utf-8"))

    def run_case(c):
        # 제안 방식 (GraphRAG 하이브리드)
        llm = LLM()
        t0 = time.time()
        rep, _ = check(c["text"], c.get("format", "novel"), store, llm, spec["episode"])
        ours_t = time.time() - t0
        cs = rep["conflicts"]
        # 기준선 (원고 전체 입력)
        bl = LLM(model=config.BASELINE_MODEL)
        t0 = time.time()
        b = bl.structured(BASELINE_SYSTEM, f"[기존 원고 전체]\n{manuscript}\n\n[새 장면]\n{c['text']}", XBaseline, purpose="baseline")
        base_t = time.time() - t0
        return {
            "id": c["id"], "expected": c["expected"], "note": c["note"], "set": c.get("set", "dev"),
            "ours": [x.type for x in cs], "rule_only": [x.type for x in cs if x.source == "rule"],
            "baseline": [x.type for x in b.conflicts],
            "ours_detail": [{"type": x.type, "source": x.source, "explanation": x.explanation} for x in cs],
            "baseline_detail": [x.model_dump() for x in b.conflicts],
            "ours_sec": round(ours_t, 2), "baseline_sec": round(base_t, 2),
            "ours_usage": llm.usage.to_dict(), "baseline_usage": bl.usage.to_dict(),
        }

    print(f"테스트 케이스 {len(spec['cases'])}개 × {args.runs}회 평가 중…")
    runs: list[list[dict]] = []
    for i in range(args.runs):
        with ThreadPoolExecutor(args.workers) as ex:
            runs.append(list(ex.map(run_case, spec["cases"])))
        print(f"  {i + 1}회차 완료")
    rows = [r for run in runs for r in run]   # 시간·토큰 평균용 (전체 실행)

    def total(key, field):
        return sum(r[key][field] for r in rows)

    def agg(key: str, subset: str | None = None) -> dict:
        """실행별 지표의 평균과 범위. LLM 출력이 실행마다 달라지므로 한 번의 값만 보고하지 않는다."""
        ms = [metrics([r for r in run if subset is None or r["set"] == subset], key) for run in runs]
        out = {"runs": ms}
        for k in ("precision", "recall", "f1"):
            vs = [m[k] for m in ms]
            out[k] = round(sum(vs) / len(vs), 3)
            out[k + "_range"] = [min(vs), max(vs)]
        out["type_match"] = f"{sum(int(m['type_match'].split('/')[0]) for m in ms)}/{sum(m['TP'] for m in ms)}"
        return out

    def cost(key: str) -> dict:
        return {"avg_sec": round(sum(r[key.replace('_usage', '_sec')] for r in rows) / len(rows), 2),
                "avg_input_tokens": round(total(key, "input_tokens") / len(rows)),
                "avg_output_tokens": round(total(key, "output_tokens") / len(rows)),
                "avg_cost_usd": round(total(key, "cost_usd") / len(rows), 5)}

    summary = {
        "model": config.LLM_MODEL, "baseline_model": config.BASELINE_MODEL, "cases": len(spec["cases"]),
        "runs": args.runs,
        "positives": sum(1 for c in spec["cases"] if c["expected"]),
        "manuscript_chars": len(manuscript),
        "methods": {
            "ours": {**agg("ours"), **cost("ours_usage")},
            "rule_only": agg("rule_only"),
            "baseline": {**agg("baseline"), **cost("baseline_usage")},
        },
        "held_out": {k: agg(k, "held_out") for k in ("ours", "rule_only", "baseline")},
        "held_out_cases": sum(1 for c in spec["cases"] if c.get("set") == "held_out"),
        "build": build_info,
    }
    (HERE / f"{args.out}.json").write_text(json.dumps({"summary": summary, "runs": runs}, ensure_ascii=False, indent=1), encoding="utf-8")

    def cell(x: dict, k: str) -> str:
        lo, hi = x[k + "_range"]
        return f"{x[k]:.2f}" if lo == hi else f"{x[k]:.2f} ({lo:.2f}~{hi:.2f})"

    m = summary["methods"]
    md = [f"# 성능 검증 결과\n", f"- 모델: {summary['model']} (기준선: {summary['baseline_model']})",
          f"- 테스트 장면 {summary['cases']}개 (모순 {summary['positives']}개, 정상 {summary['cases'] - summary['positives']}개) × {args.runs}회 실행, 표의 값은 평균 (최소~최대)",
          f"- 기존 원고 길이: {summary['manuscript_chars']:,}자\n",
          "| 방식 | Precision | Recall | F1 | 유형 일치 | 평균 시간(s) | 평균 입력 토큰 | 평균 출력 토큰 |",
          "|---|---|---|---|---|---|---|---|"]
    for k, label in [("ours", "제안 (GraphRAG 하이브리드)"), ("rule_only", "규칙 검사만"), ("baseline", "기준선 (원고 전체 입력)")]:
        x = m[k]
        md.append(f"| {label} | {cell(x, 'precision')} | {cell(x, 'recall')} | {cell(x, 'f1')} | {x['type_match']} | "
                  f"{x.get('avg_sec', '-')} | {x.get('avg_input_tokens', '-')} | {x.get('avg_output_tokens', '-')} |")
    if summary["held_out_cases"]:
        md += [f"\n## 튜닝에 쓰지 않은 장면만 ({summary['held_out_cases']}개)\n",
               "규칙과 프롬프트를 고칠 때 참고한 장면을 빼고, 그 뒤에 새로 쓴 장면만으로 계산한 값이다.\n",
               "| 방식 | Precision | Recall | F1 |", "|---|---|---|---|"]
        for k, label in [("ours", "제안 (GraphRAG 하이브리드)"), ("rule_only", "규칙 검사만"), ("baseline", "기준선 (원고 전체 입력)")]:
            x = summary["held_out"][k]
            md.append(f"| {label} | {cell(x, 'precision')} | {cell(x, 'recall')} | {cell(x, 'f1')} |")
    if build_info:
        md.append(f"\n그래프 구축(1회): {build_info.get('seconds')}s, 토큰 {build_info['usage']['input_tokens'] + build_info['usage']['output_tokens']:,}")
    md.append(f"\n## 케이스별 결과 (모순으로 판정한 횟수 / {args.runs}회, ★ = 튜닝에 쓰지 않은 장면)\n\n| id | 정답 | 제안 | 기준선 | 메모 |\n|---|---|---|---|---|")
    for i, c in enumerate(spec["cases"]):
        def hits(key):
            n = sum(1 for run in runs if run[i][key])
            types = sorted({t for run in runs for t in run[i][key]})
            return f"{n}/{args.runs}" + (f" ({', '.join(types)})" if types else "")
        md.append(f"| {c['id']}{'' if c.get('set', 'dev') == 'dev' else ' ★'} | {c['expected'] or '없음'} | {hits('ours')} | {hits('baseline')} | {c['note']} |")
    (HERE / f"{args.out}.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
