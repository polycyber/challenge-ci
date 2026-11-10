"""Diagnostics: what went wrong, where, and how to fix it.

Every problem the pipeline finds is a Diagnostic with a stable code (documented
in docs/errors.md), a one-line message, an optional hint telling the author how
to fix it, and the file/line it points at. The Reporter prints them for humans
in a terminal, or as GitHub annotations (shown inline on the pull request diff)
plus a job summary when running in GitHub Actions.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

ERROR = "error"
WARNING = "warning"
NOTICE = "notice"

_LEVEL_ORDER = {ERROR: 0, WARNING: 1, NOTICE: 2}

DOCS_BASE = os.environ.get(
    "CHALLENGE_CI_DOCS",
    "https://github.com/polycyber/challenge-ci/blob/main/docs",
)


@dataclass
class Diagnostic:
    level: str
    code: str
    message: str
    hint: str = ""
    file: Path | None = None
    line: int | None = None
    challenge: str = ""
    details: str = ""  # long text (logs), printed in a collapsible group

    @property
    def doc_url(self) -> str:
        return f"{DOCS_BASE}/errors.md#{self.code.lower()}"


@dataclass
class Reporter:
    root: Path
    github: bool = False
    color: bool = False
    diagnostics: list[Diagnostic] = field(default_factory=list)
    _summary: list[str] = field(default_factory=list)
    # challenge label -> error codes accepted for it (overrides.<path>.allow)
    allowed: object = None
    _pending: list[Diagnostic] = field(default_factory=list)

    @classmethod
    def auto(cls, root: Path) -> "Reporter":
        github = os.environ.get("GITHUB_ACTIONS") == "true"
        color = not github and sys.stderr.isatty() and not os.environ.get("NO_COLOR")
        return cls(root=root, github=github, color=color)

    # ── collecting ────────────────────────────────────────────────────────
    def add(self, diag: Diagnostic) -> Diagnostic:
        if diag.level == ERROR and diag.challenge and callable(self.allowed) and diag.code in self.allowed(diag.challenge):
            diag.level = WARNING
            diag.message += " (accepted for this challenge: overrides.allow in .challenge-ci.yml)"
        self.diagnostics.append(diag)
        self._emit(diag)
        return diag

    def error(self, code: str, message: str, **kw) -> Diagnostic:
        return self.add(Diagnostic(ERROR, code, message, **kw))

    def warning(self, code: str, message: str, **kw) -> Diagnostic:
        return self.add(Diagnostic(WARNING, code, message, **kw))

    def notice(self, code: str, message: str, **kw) -> Diagnostic:
        return self.add(Diagnostic(NOTICE, code, message, **kw))

    def errors(self, challenge: str | None = None) -> list[Diagnostic]:
        return [
            d for d in self.diagnostics
            if d.level == ERROR and (challenge is None or d.challenge == challenge)
        ]

    # ── output ────────────────────────────────────────────────────────────
    def _rel(self, path: Path | None) -> str:
        if path is None:
            return ""
        try:
            return str(Path(path).resolve().relative_to(self.root.resolve()))
        except ValueError:
            return str(path)

    def _paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def _emit(self, d: Diagnostic) -> None:
        loc = self._rel(d.file)
        if d.line and loc:
            loc = f"{loc}:{d.line}"
        if self.github:
            # The log line now; the annotation (shown on the PR diff) at the end
            # of the step, see flush_annotations().
            print(f"{d.level.upper()} {d.code}{f' [{d.challenge}]' if d.challenge else ''} {loc}: {d.message}"
                  + (f"\n  How to fix: {d.hint}" if d.hint else ""), flush=True)
            self._pending.append(d)
            if d.details:
                print(f"::group::{d.code} details", flush=True)
                print(d.details.rstrip(), flush=True)
                print("::endgroup::", flush=True)
            return

        tag = {ERROR: ("ERROR", "1;31"), WARNING: ("WARN ", "1;33"), NOTICE: ("NOTE ", "1;36")}[d.level]
        head = self._paint(tag[0], tag[1]) + " " + self._paint(d.code, "1")
        if d.challenge:
            head += f" [{d.challenge}]"
        lines = [head + (f" {loc}" if loc else "")]
        lines.append(f"      {d.message}")
        if d.hint:
            hint_lines = d.hint.splitlines() or [""]
            lines.append("      " + self._paint("fix: ", "32") + hint_lines[0])
            lines.extend("           " + h for h in hint_lines[1:])
        if d.details:
            lines.append(_indent(d.details.rstrip(), "      │ "))
        print("\n".join(lines), file=sys.stderr, flush=True)

    def flush_annotations(self) -> None:
        """Turn the diagnostics into GitHub annotations, within GitHub's limits.

        GitHub keeps at most 10 annotations of each level per step: past
        that, the rest silently disappear from the pull request. When a level
        has more, they are grouped one annotation per file (at its first
        problem), and anything still over the limit is counted in a last
        annotation that points to the job summary, which always lists all.
        """
        if not self.github or not self._pending:
            return
        pending, self._pending = self._pending, []
        for level in (ERROR, WARNING, NOTICE):
            diags = [d for d in pending if d.level == level]
            if not diags:
                continue
            if len(diags) <= ANNOTATION_LIMIT:
                for d in diags:
                    self._annotate(level, d.file, d.line, f"{d.code}" + (f" ({d.challenge})" if d.challenge else ""),
                                   _body(d))
                continue
            by_file: dict[str, list[Diagnostic]] = {}
            for d in diags:
                by_file.setdefault(self._rel(d.file) if d.file else "", []).append(d)
            files = list(by_file.items())
            shown = files if len(files) <= ANNOTATION_LIMIT else files[:ANNOTATION_LIMIT - 1]
            for rel, ds in shown:
                first = min(ds, key=lambda d: d.line or 0)
                lines = [f"line {d.line}: {d.code}: {d.message}" if d.line else f"{d.code}: {d.message}" for d in ds]
                body = "\n".join(lines) + "\n\nEvery problem, with how to fix it, is in the job summary."
                self._annotate(level, first.file, first.line, f"{len(ds)} {level}(s)" + (f" ({first.challenge})" if first.challenge else ""), body)
            rest = files[len(shown):]
            if rest:
                n = sum(len(ds) for _, ds in rest)
                self._annotate(level, None, None, f"{n} more {level}(s)",
                               f"{n} more {level}(s) in {len(rest)} other file(s), not shown inline because GitHub keeps "
                               f"only {ANNOTATION_LIMIT} annotations per level and step. The job summary lists all of them.")

    def _annotate(self, level: str, file, line, title: str, body: str) -> None:
        props = [f"title={_gh_prop(title)}"]
        if file:
            props.insert(0, f"file={self._rel(file)}")
            if line:
                props.insert(1, f"line={line}")
        print(f"::{level} {','.join(props)}::{_gh_escape(body)}", flush=True)

    def step(self, text: str) -> None:
        """A progress line (stage started / passed)."""
        if self.github:
            print(text, flush=True)
        else:
            print(self._paint("==> ", "1;34") + text, file=sys.stderr, flush=True)

    def ok(self, text: str) -> None:
        mark = "✔" if not self.github else "✅"
        print(self._paint(f"  {mark} ", "32") + text, file=sys.stderr if not self.github else sys.stdout, flush=True)

    def group(self, title: str, body: str) -> None:
        if self.github:
            print(f"::group::{title}\n{body.rstrip()}\n::endgroup::", flush=True)
        else:
            print(self._paint(f"--- {title}", "2"), file=sys.stderr)
            print(_indent(body.rstrip(), "  │ "), file=sys.stderr, flush=True)

    def mask(self, secret: str) -> None:
        """Hide a value (a flag) from GitHub logs."""
        if self.github and secret:
            for line in secret.splitlines():
                if line.strip():
                    print(f"::add-mask::{line}", flush=True)

    def summary(self, markdown: str) -> None:
        self._summary.append(markdown)

    def write_summary(self) -> None:
        path = os.environ.get("GITHUB_STEP_SUMMARY")
        if not path or not self._summary:
            return
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(self._summary) + "\n")


def diagnostics_table(diags: list[Diagnostic], root: Path) -> str:
    """Markdown table of diagnostics for the GitHub job summary."""
    if not diags:
        return ""
    icon = {ERROR: "❌", WARNING: "⚠️", NOTICE: "ℹ️"}
    rows = ["| | Code | Where | Problem | How to fix |", "|---|---|---|---|---|"]
    for d in sorted(diags, key=lambda d: (_LEVEL_ORDER[d.level], d.challenge, d.code)):
        where = ""
        if d.file:
            try:
                where = str(Path(d.file).resolve().relative_to(root.resolve()))
            except ValueError:
                where = str(d.file)
            if d.line:
                where += f":{d.line}"
        rows.append(
            f"| {icon[d.level]} | [`{d.code}`]({d.doc_url}) | `{where}` | "
            f"{_md_cell(d.message)} | {_md_cell(d.hint)} |"
        )
    return "\n".join(rows)


ANNOTATION_LIMIT = 10


def _body(d: Diagnostic) -> str:
    body = d.message
    if d.hint:
        body += f"\n\nHow to fix: {d.hint}"
    return body + f"\n\nDocs: {d.doc_url}"


def _gh_prop(text: str) -> str:
    return _gh_escape(text).replace(":", "%3A").replace(",", "%2C")


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", "<br>")


def _gh_escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _indent(text: str, prefix: str) -> str:
    return "\n".join(prefix + line for line in text.splitlines())
