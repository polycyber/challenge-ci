"""Just enough Dockerfile parsing for static checks.

Handles comments, line continuations and both exec ("[...]") and shell forms.
Build arguments (${VAR}) are not expanded: anything depending on them is
skipped rather than guessed.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Instruction:
    keyword: str        # upper case: FROM, COPY, ENV...
    args: str           # raw text after the keyword
    line: int           # 1-based line of the keyword


def parse(path: Path) -> list[Instruction]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[Instruction] = []
    buf, start = "", 0
    escape = "\\"
    for i, raw in enumerate(text.splitlines(), 1):
        if not buf:
            m = re.match(r"^\s*#\s*escape\s*=\s*(\S)", raw)
            if m and not out:
                escape = m.group(1)
                continue
            if raw.lstrip().startswith("#") or not raw.strip():
                continue
            start = i
        elif raw.lstrip().startswith("#"):
            continue  # comment inside a continued instruction
        line = raw.rstrip()
        if line.endswith(escape):
            buf += line[:-1] + " "
            continue
        buf += line
        kw, _, rest = buf.strip().partition(" ")
        out.append(Instruction(kw.upper(), rest.strip(), start))
        buf = ""
    if buf.strip():
        kw, _, rest = buf.strip().partition(" ")
        out.append(Instruction(kw.upper(), rest.strip(), start))
    return out


def _words(args: str) -> list[str]:
    """Exec form as a list, or shell form split like a shell would."""
    s = args.strip()
    if s.startswith("["):
        try:
            v = json.loads(s)
            if isinstance(v, list):
                return [str(x) for x in v]
        except json.JSONDecodeError:
            pass
    try:
        return shlex.split(s)
    except ValueError:
        return s.split()


def _strip_flags(words: list[str]) -> tuple[list[str], dict[str, str]]:
    flags, rest = {}, []
    for w in words:
        if w.startswith("--") and not rest:
            k, _, v = w[2:].partition("=")
            flags[k] = v
        else:
            rest.append(w)
    return rest, flags


@dataclass
class BaseImage:
    image: str
    line: int


def base_images(instrs: list[Instruction]) -> list[BaseImage]:
    """FROM images, excluding earlier build stages, scratch and ${ARG}-based names."""
    stages: set[str] = set()
    out = []
    for ins in instrs:
        if ins.keyword != "FROM":
            continue
        words, _ = _strip_flags(_words(ins.args))
        if not words:
            continue
        image = words[0]
        if len(words) >= 3 and words[1].lower() == "as":
            stages.add(words[2].lower())
        if image.lower() in stages or image == "scratch" or "$" in image:
            continue
        out.append(BaseImage(image, ins.line))
    return out


def unpinned(image: str) -> bool:
    """True when the image has no tag (implicitly :latest) or uses :latest, and no digest."""
    if "@" in image:
        return False
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return True
    return last.rsplit(":", 1)[1] == "latest"


@dataclass
class Copied:
    source: Path        # absolute path in the build context
    line: int


def copied_sources(instrs: list[Instruction], context: Path) -> list[Copied]:
    """Local files and directories COPY/ADD take from the build context (not from other stages or URLs)."""
    out = []
    for ins in instrs:
        if ins.keyword not in ("COPY", "ADD"):
            continue
        words, flags = _strip_flags(_words(ins.args))
        if "from" in flags or len(words) < 2:
            continue
        for src in words[:-1]:
            if "://" in src or "$" in src:
                continue
            for p in sorted(context.glob(src.lstrip("/"))) if any(c in src for c in "*?[") else [context / src.lstrip("/")]:
                if p.exists():
                    out.append(Copied(p.resolve(), ins.line))
    return out


def env_values(instrs: list[Instruction]) -> list[tuple[str, str, int]]:
    """(name, value, line) of every ENV and ARG default."""
    out = []
    for ins in instrs:
        if ins.keyword not in ("ENV", "ARG"):
            continue
        words = _words(ins.args)
        if ins.keyword == "ENV" and len(words) >= 2 and "=" not in words[0]:
            out.append((words[0], " ".join(words[1:]), ins.line))  # legacy `ENV KEY value`
            continue
        for w in words:
            if "=" in w:
                k, _, v = w.partition("=")
                out.append((k, v, ins.line))
    return out


def entry_programs(instrs: list[Instruction]) -> list[tuple[str, int]]:
    """The program the last ENTRYPOINT (else CMD) starts, if it is a path."""
    for kw in ("ENTRYPOINT", "CMD"):
        found = [i for i in instrs if i.keyword == kw]
        if found:
            ins = found[-1]
            words = _words(ins.args)
            if not ins.args.strip().startswith("["):
                return []  # shell form: /bin/sh -c runs it, no exec bit needed on the line itself
            if words and ("/" in words[0] or words[0].endswith(".sh")):
                return [(words[0], ins.line)]
            return []
    return []


def run_text(instrs: list[Instruction]) -> str:
    return "\n".join(i.args for i in instrs if i.keyword == "RUN")
