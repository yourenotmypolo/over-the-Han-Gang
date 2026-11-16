"""매체별 어댑터: 원고를 회차·장면 단위로 자른다.

어댑터만 바꾸면 같은 추출·그래프·판정 엔진을 다른 매체에 쓸 수 있다.
- novel : "# 1화", "제1화", "1화. 제목", "Chapter 1" 로 회차 구분, "***", "* * *", "---" 로 장면 구분
- script: "1화" / "#1" 로 회차 구분, "S#3." 또는 "씬 3" 같은 씬 헤더로 장면 구분
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class RawScene:
    episode: int
    scene_no: int
    title: str
    text: str


EPISODE_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:제\s*)?(\d+)\s*화\b.*$|^\s*(?:#+\s*)?chapter\s+(\d+)\b.*$|^\s*#\s*(\d+)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
NOVEL_SCENE_BREAK_RE = re.compile(r"^\s*(?:\*\s*\*\s*\*|-{3,}|◇+|◆+)\s*$", re.MULTILINE)
SCRIPT_SCENE_RE = re.compile(r"^\s*(?:S\s*#\s*\d+|씬\s*\d+|SCENE\s*\d+)\b.*$", re.IGNORECASE | re.MULTILINE)


def _split_episodes(text: str, default_episode: int = 1) -> list[tuple[int, str, str]]:
    """[(회차 번호, 회차 제목 줄, 본문)]"""
    matches = list(EPISODE_RE.finditer(text))
    if not matches:
        return [(default_episode, "", text.strip())]
    out = []
    for i, m in enumerate(matches):
        num = int(next(g for g in m.groups() if g))
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        if body:
            out.append((num, m.group(0).strip().lstrip("#").strip(), body))
    return out


def parse_novel(text: str, default_episode: int = 1) -> list[RawScene]:
    scenes: list[RawScene] = []
    for ep, title, body in _split_episodes(text, default_episode):
        parts = [p.strip() for p in NOVEL_SCENE_BREAK_RE.split(body) if p.strip()]
        for i, p in enumerate(parts, 1):
            scenes.append(RawScene(ep, i, title, p))
    return scenes


def parse_script(text: str, default_episode: int = 1) -> list[RawScene]:
    scenes: list[RawScene] = []
    for ep, title, body in _split_episodes(text, default_episode):
        heads = list(SCRIPT_SCENE_RE.finditer(body))
        if not heads:
            scenes.append(RawScene(ep, 1, title, body))
            continue
        pre = body[: heads[0].start()].strip()
        n = 0
        for i, h in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
            chunk = body[h.start():end].strip()
            if i == 0 and pre:
                chunk = pre + "\n" + chunk
            n += 1
            scenes.append(RawScene(ep, n, h.group(0).strip(), chunk))
    return scenes


ADAPTERS = {"novel": parse_novel, "script": parse_script}


def parse(text: str, fmt: str = "novel", default_episode: int = 1) -> list[RawScene]:
    if fmt not in ADAPTERS:
        raise ValueError(f"지원하지 않는 형식: {fmt} (가능: {', '.join(ADAPTERS)})")
    return ADAPTERS[fmt](text.replace("\r\n", "\n"), default_episode)
