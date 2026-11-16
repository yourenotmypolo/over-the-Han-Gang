"""분량 확장 실험: 원고가 길어질 때 '검사 1회'의 입력 토큰·시간이 어떻게 변하는지 잰다.

같은 새 장면(probe)을, 기존 원고가 N화 분량일 때 각각 검사한다.
- 제안 방식: N화까지 구축한 그래프에서 관련 서브그래프만 뽑아 검사
- 기준선   : N화까지의 원고 전체 + 새 장면을 LLM 에 그대로 입력

실행 (프로젝트 폴더에서):
    python -m eval.run_scale "C:\\path\\novel.txt" --sizes 5,10,20,40
    python -m eval.run_scale data/sample_manuscript.md --sizes 2,4 --probes 1
결과: eval/scale_results.md, eval/scale_results.json  (원고 본문은 결과 파일에 넣지 않는다)

정답지가 없는 원고이므로 정확도는 재지 않는다. 비용(토큰)과 시간만 비교한다.
그래프 구축은 회차마다 한 번 드는 비용이라 누적 값을 따로 보고한다.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from app import config
from app.adapters import parse
from app.llm import LLM
from app.models import XBaseline
from app.pipeline import check, ingest_scene
from app.store import MemoryStore
from eval.run_eval import BASELINE_SYSTEM

HERE = Path(__file__).resolve().parent


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def chunk_as_episodes(text: str, size: int) -> str:
    """회차 구분이 없는 원고를 문단 경계에서 size 자 안팎으로 잘라 '# N화' 머리말을 붙인다."""
    paras, out, buf, n = re.split(r"\n\s*\n|\n", text), [], [], 1
    for p in paras:
        buf.append(p)
        if sum(len(x) for x in buf) >= size:
            out.append(f"# {n}화\n\n" + "\n\n".join(buf))
            buf, n = [], n + 1
    if buf:
        out.append(f"# {n}화\n\n" + "\n\n".join(buf))
    return "\n\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manuscript")
    ap.add_argument("--format", default="novel")
    ap.add_argument("--sizes", default="5,10,20,40", help="기존 원고 분량(회차 수) 목록")
    ap.add_argument("--probes", type=int, default=3, help="검사할 새 장면 수 (가장 큰 분량 다음 회차들에서 가져옴)")
    ap.add_argument("--probe-chars", type=int, default=1500, help="새 장면 하나의 최대 길이")
    ap.add_argument("--chunk", type=int, default=5000, help="회차 구분을 못 찾았을 때 이 글자 수로 잘라 회차로 삼는다")
    ap.add_argument("--episode-regex", default="", help="회차 경계가 되는 줄의 정규식 (예: '^#$'). 지정하면 그 줄을 '# N화' 로 바꿔 읽는다")
    ap.add_argument("--max-chars", type=int, default=0, help="원고 앞부분 이 글자 수까지만 사용 (0 = 전체)")
    args = ap.parse_args()

    text = read_text(Path(args.manuscript)).replace("\r\n", "\n")
    if args.max_chars:
        text = text[: args.max_chars]
    if args.episode_regex:
        # 회차 머리말 줄부터 시작해 필요한 회차까지만 쓴다. 정규식에 숫자 그룹이 있으면 원래 회차 번호를 유지.
        need = max(int(x) for x in args.sizes.split(",")) + args.probes + 1
        ms = list(re.compile(args.episode_regex, re.M).finditer(text))[: need + 1]
        if not ms:
            raise SystemExit("--episode-regex 에 맞는 줄이 없습니다.")
        parts = []
        for i, m in enumerate(ms[:need]):
            end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
            num = m.group(1) if m.groups() and m.group(1) else str(i + 1)
            parts.append(f"# {num}화\n\n{text[m.end():end].strip()}")
        text = "\n\n".join(parts)
    raws = parse(text, args.format)
    if len({r.episode for r in raws}) < 2:
        print(f"회차 구분을 찾지 못해 {args.chunk:,}자 단위로 나눕니다.")
        raws = parse(chunk_as_episodes(text, args.chunk), args.format)
    episodes: list[int] = []
    for r in raws:
        if r.episode not in episodes:
            episodes.append(r.episode)
    sizes = sorted({int(x) for x in args.sizes.split(",")})
    sizes = [s for s in sizes if s < len(episodes)]
    if not sizes:
        raise SystemExit(f"회차가 {len(episodes)}개뿐이라 --sizes 를 더 작게 지정해야 합니다.")
    print(f"회차 {len(episodes)}개, 장면 {len(raws)}개, {len(text):,}자 → 분량 {sizes}화에서 측정")

    probes = [r.text[: args.probe_chars] for r in raws if r.episode in episodes[sizes[-1]: sizes[-1] + args.probes]][: args.probes]
    store = MemoryStore(path=HERE / "scale_graph.json", persist=False)
    store.clear_meta = lambda: None
    store.intended_signatures = lambda: set()

    build_llm, build_sec, rows, done = LLM(), 0.0, [], 0
    for n in sizes:
        t0 = time.time()
        for r in raws:
            if r.episode in episodes[done:n]:
                print(f"  구축 {r.episode}화 #{r.scene_no}")
                ingest_scene(r, store, build_llm)
        build_sec += time.time() - t0
        done = n
        prev = "\n\n".join(f"# {r.episode}화\n{r.text}" for r in raws if r.episode in episodes[:n])

        ours_in = ours_out = base_in = base_out = 0
        ours_t = base_t = 0.0
        base_err = ""
        for p in probes:
            llm = LLM()
            t0 = time.time()
            check(p, args.format, store, llm, episodes[n - 1] + 1)
            ours_t += time.time() - t0
            ours_in += llm.usage.input_tokens
            ours_out += llm.usage.output_tokens
            if base_err:
                continue
            bl = LLM(model=config.BASELINE_MODEL)
            t0 = time.time()
            try:
                bl.structured(BASELINE_SYSTEM, f"[기존 원고 전체]\n{prev}\n\n[새 장면]\n{p}", XBaseline, purpose="baseline")
                base_t += time.time() - t0
                base_in += bl.usage.input_tokens
                base_out += bl.usage.output_tokens
            except Exception as e:   # 입력 한도 초과 등: 그 자체가 결과다
                base_err = f"{type(e).__name__}: {str(e)[:120]}"
        k = len(probes)
        bu = build_llm.usage
        rows.append({
            "episodes": n, "chars": len(prev), "entities": len(store.entities()), "facts": len(store.facts()),
            "ours_input_tokens": round(ours_in / k), "ours_output_tokens": round(ours_out / k), "ours_sec": round(ours_t / k, 2),
            "baseline_input_tokens": None if base_err else round(base_in / k),
            "baseline_output_tokens": None if base_err else round(base_out / k),
            "baseline_sec": None if base_err else round(base_t / k, 2), "baseline_error": base_err,
            "build_tokens_cumulative": bu.input_tokens + bu.output_tokens, "build_sec_cumulative": round(build_sec, 1),
        })
        print(f"[{n}화] 제안 {rows[-1]['ours_input_tokens']:,}토큰 / 기준선 "
              f"{'실패' if base_err else format(rows[-1]['baseline_input_tokens'], ',')}토큰")
        (HERE / "scale_results.json").write_text(json.dumps({"model": config.LLM_MODEL, "probes": k, "rows": rows},
                                                            ensure_ascii=False, indent=1), encoding="utf-8")

    md = ["# 분량 확장 실험\n", f"- 모델: {config.LLM_MODEL} (기준선: {config.BASELINE_MODEL})",
          f"- 같은 새 장면 {len(probes)}개(각 최대 {args.probe_chars:,}자)를 기존 원고 분량만 바꿔 가며 검사, 값은 장면당 평균",
          "- 정답지가 없는 원고라 정확도는 재지 않았다. 비용과 시간만 비교한다.\n",
          "| 기존 원고 | 글자 수 | 그래프 사실 수 | 제안: 입력 토큰 | 제안: 시간(s) | 기준선: 입력 토큰 | 기준선: 시간(s) | 그래프 구축 누적 토큰 |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        b_tok = "입력 실패" if r["baseline_error"] else f"{r['baseline_input_tokens']:,}"
        b_sec = "-" if r["baseline_error"] else r["baseline_sec"]
        md.append(f"| {r['episodes']}화 | {r['chars']:,} | {r['facts']:,} | {r['ours_input_tokens']:,} | {r['ours_sec']} | "
                  f"{b_tok} | {b_sec} | {r['build_tokens_cumulative']:,} |")
    a, z = rows[0], rows[-1]
    md.append(f"\n원고가 {a['episodes']}화에서 {z['episodes']}화로 {z['chars'] / a['chars']:.1f}배 늘 때, "
              f"제안 방식의 검사 1회 입력 토큰은 {z['ours_input_tokens'] / a['ours_input_tokens']:.1f}배"
              + ("" if z["baseline_error"] or a["baseline_error"] else
                 f", 기준선은 {z['baseline_input_tokens'] / a['baseline_input_tokens']:.1f}배") + "가 되었다.")
    errs = [r for r in rows if r["baseline_error"]]
    if errs:
        md.append(f"\n기준선은 {errs[0]['episodes']}화 분량부터 입력에 실패했다: {errs[0]['baseline_error']}")
    md.append("\n그래프 구축 토큰은 회차를 처음 등록할 때 한 번 드는 비용이다. 검사 1회 비용과는 따로 봐야 한다.")
    (HERE / "scale_results.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
