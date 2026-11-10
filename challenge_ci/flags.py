"""Deciding whether a solver's output contains an accepted flag.

The matching follows CTFd: static flags compare exactly (or ignoring case
with data: case_insensitive), regex flags must match the whole submission.
When no flag matches, the message explains how close the nearest candidate
was without printing the real flag (CI logs may be visible to others).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Something that looks like a flag: prefix{...}
_CANDIDATE = re.compile(r"[A-Za-z0-9_\-]{2,32}\{[^\s{}]{0,256}\}")


@dataclass
class Flag:
    content: str
    type: str = "static"
    case_insensitive: bool = False

    def matches(self, submission: str) -> bool:
        if self.type == "regex":
            flags = re.IGNORECASE if self.case_insensitive else 0
            try:
                return re.fullmatch(self.content, submission, flags) is not None
            except re.error:
                return False
        if self.case_insensitive:
            return submission.lower() == self.content.lower()
        return submission == self.content


@dataclass
class Verdict:
    ok: bool
    message: str = ""
    hint: str = ""


@dataclass
class FlagMatcher:
    flags: list[Flag]

    @classmethod
    def from_challenge(cls, data: dict[str, Any]) -> "FlagMatcher":
        out = []
        for f in data.get("flags") or []:
            if isinstance(f, str):
                out.append(Flag(f))
            elif isinstance(f, dict) and isinstance(f.get("content"), str):
                out.append(Flag(f["content"], f.get("type") or "static", f.get("data") == "case_insensitive"))
        return cls(out)

    def static_values(self) -> list[str]:
        return [f.content for f in self.flags if f.type == "static"]

    def check(self, stdout: str) -> Verdict:
        if not self.flags:
            return Verdict(False, "challenge.yml has no flags to compare with")
        # 1. a line that is exactly a flag (after trimming) or contains one
        lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
        candidates = list(dict.fromkeys(lines + _CANDIDATE.findall(stdout)))
        for cand in candidates:
            if any(f.matches(cand) for f in self.flags):
                return Verdict(True)
        # static flags embedded anywhere in the output
        for f in self.flags:
            if f.type == "static":
                hay, needle = (stdout.lower(), f.content.lower()) if f.case_insensitive else (stdout, f.content)
                if needle in hay:
                    return Verdict(True)

        if not stdout.strip():
            return Verdict(False, "the solver exited successfully but printed nothing on stdout",
                           "Print the flag on standard output (print(flag)). Output on stderr is not searched for the flag.")
        # The value that goes between the braces, printed on its own.
        for f in self.flags:
            if f.type != "static" or "{" not in f.content or not f.content.endswith("}"):
                continue
            prefix, inner = f.content[:-1].split("{", 1)
            if len(inner) >= 3:
                hay, needle = (stdout.lower(), inner.lower()) if f.case_insensitive else (stdout, inner)
                if re.search(rf"(?<![\w{{]){re.escape(needle)}(?![\w}}])", hay):
                    return Verdict(False, "the solver printed the value that goes between the flag's braces, "
                                          f"not the complete flag {prefix}{{...}}",
                                   f"Print the whole flag, as players submit it: print(f\"{prefix}{{{{{{value}}}}}}\") "
                                   "(see the solver spec, section 3).")
        found = _CANDIDATE.findall(stdout)
        if not found:
            return Verdict(False, "the solver exited successfully but its output contains no flag",
                           "Print the flag itself on standard output, e.g. print(flag). "
                           "The output is searched for the exact flags listed in challenge.yml.")
        statics = [f for f in self.flags if f.type == "static"]
        if not statics:
            return Verdict(False, f"the solver printed {len(found)} flag-like value(s), none matching the regex flag(s) of challenge.yml",
                           "Check the regex in challenge.yml against what the solver prints.")
        best = min(((c, f, _distance(c, f.content)) for c in found for f in statics), key=lambda t: t[2])
        cand, flag, dist = best
        return Verdict(False, f"the solver printed a flag that is not in challenge.yml ({_describe_gap(cand, flag.content)})",
                       "Either the flag in challenge.yml is out of date, or the deployed challenge serves another flag "
                       "(a FLAG in the Dockerfile/compose env or a flag.txt that differs). Make them identical.")


def _distance(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _describe_gap(got: str, want: str) -> str:
    if got.lower() == want.lower():
        return "it differs only in upper/lower case; set data: case_insensitive on the flag if both should be accepted"
    if got.strip() == want.strip():
        return "it differs only by surrounding whitespace"
    if "{" in got and "{" in want and got.split("{", 1)[1] == want.split("{", 1)[1]:
        # The prefix is the public flag format, safe to show.
        return (f"only the prefix differs: {got.split('{', 1)[0]}{{...}} instead of "
                f"{want.split('{', 1)[0]}{{...}} as in challenge.yml")
    if len(got) != len(want):
        rel = "longer" if len(got) > len(want) else "shorter"
        pos = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        return f"it is {abs(len(got) - len(want))} character(s) {rel} than the closest flag, first difference at character {pos + 1}"
    diffs = [i + 1 for i, (a, b) in enumerate(zip(got, want)) if a != b]
    shown = ", ".join(map(str, diffs[:5])) + ("…" if len(diffs) > 5 else "")
    return f"same length as the closest flag, {len(diffs)} character(s) differ (positions {shown})"
