"""YAML loading that remembers where every value came from.

Plain yaml.safe_load loses line numbers and silently keeps the last of two
duplicate keys. Authors need "line 12: flags is defined twice", so this module
composes the node tree first, records the line of every key path, reports
duplicate keys, and turns parser errors into messages with a likely cause.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

Path_ = tuple  # a key path such as ("deploy_parameters", "published_ports", 0)


@dataclass
class LoadedYaml:
    data: Any
    lines: dict[Path_, int] = field(default_factory=dict)
    duplicates: list[tuple[Path_, int, int]] = field(default_factory=list)  # (path, first line, second line)

    def line(self, *path: Any) -> int | None:
        """Line of the deepest existing prefix of path (1-based)."""
        p = tuple(path)
        while p:
            if p in self.lines:
                return self.lines[p]
            p = p[:-1]
        return self.lines.get((), None)


class YamlError(Exception):
    def __init__(self, message: str, line: int | None, hint: str):
        super().__init__(message)
        self.message = message
        self.line = line
        self.hint = hint


def load(path: Path) -> LoadedYaml:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise YamlError(
            f"{path.name} is not valid UTF-8 ({exc.reason} at byte {exc.start})",
            None,
            "Save the file as UTF-8 (most editors have an 'encoding' option in the status bar).",
        ) from exc
    return loads(text)


def loads(text: str) -> LoadedYaml:
    if "\t" in text:
        for i, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip(" ")
            if stripped.startswith("\t"):
                raise YamlError(
                    "a line is indented with a TAB character; YAML only allows spaces",
                    i,
                    "Replace the tab(s) at the start of this line with spaces.",
                )
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        data = yaml.safe_load(text)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = mark.line + 1 if mark else None
        bad_line = text.splitlines()[mark.line] if mark and mark.line < len(text.splitlines()) else ""
        raise YamlError(_describe(exc), line, _hint_for(exc, bad_line)) from exc
    except yaml.YAMLError as exc:
        raise YamlError(str(exc), None, "Check the file with a YAML linter (e.g. yamllint).") from exc

    out = LoadedYaml(data=data)
    if node is not None:
        _walk(node, (), out)
    return out


def _walk(node: yaml.Node, path: Path_, out: LoadedYaml) -> None:
    out.lines.setdefault(path, node.start_mark.line + 1)
    if isinstance(node, yaml.MappingNode):
        seen: dict[Any, int] = {}
        for key_node, value_node in node.value:
            key = key_node.value if isinstance(key_node, yaml.ScalarNode) else str(key_node.value)
            key_line = key_node.start_mark.line + 1
            if key in seen:
                out.duplicates.append((path + (key,), seen[key], key_line))
            else:
                seen[key] = key_line
            out.lines[path + (key,)] = key_line
            _walk(value_node, path + (key,), out)
            out.lines[path + (key,)] = key_line
    elif isinstance(node, yaml.SequenceNode):
        for i, item in enumerate(node.value):
            _walk(item, path + (i,), out)


def _describe(exc: yaml.MarkedYAMLError) -> str:
    parts = [p for p in (exc.context, exc.problem) if p]
    msg = "; ".join(parts) if parts else str(exc)
    mark = exc.problem_mark
    if mark is not None:
        msg += f" (line {mark.line + 1}, column {mark.column + 1})"
    return f"invalid YAML: {msg}"


_SPECIAL_START = re.compile(r"^\s*(?:-\s+)?[\w.-]+:\s+([!&*@`%|>{\[])")


def _hint_for(exc: yaml.MarkedYAMLError, bad_line: str) -> str:
    problem = (exc.problem or "") + " " + (exc.context or "")
    m = _SPECIAL_START.match(bad_line)
    if "tag" in problem or (m and m.group(1) == "!"):
        return ("A value starting with '!' is read as a YAML tag. Put the value in quotes, "
                "e.g. author: \"!ntrus'!on\" (inside double quotes, write a double quote as \\\").")
    if m and m.group(1) in "&*":
        return f"A value starting with '{m.group(1)}' is read as a YAML anchor/alias. Put the value in quotes."
    if m and m.group(1) in "@`%":
        return f"A value cannot start with '{m.group(1)}' in YAML. Put the value in quotes."
    if "flow sequence" in problem or "flow mapping" in problem:
        return ("Inside [ ... ] or { ... }, characters like { } , : have a special meaning, so a value such as "
                "[polycyber{x}] breaks. Quote the value ([\"polycyber{x}\"]) or use a block list:\n"
                "flags:\n  - polycyber{x}")
    if "mapping values are not allowed" in problem:
        return ("This line has a ': ' inside an unquoted value (YAML thinks it starts a new key). "
                "Quote the whole value, or use a block scalar: `description: |-` then the text indented on the next lines.")
    if "could not find expected ':'" in problem or "simple key" in problem:
        return ("YAML expected 'key: value' here. Check the indentation of this line and the one before, "
                "and that multi-line text is under a `|-` block.")
    if "found character that cannot start any token" in problem:
        return "This line starts with a character YAML cannot parse unquoted. Quote the value."
    if "expected <block end>" in problem or "did not find expected" in problem:
        return "The indentation is inconsistent here. All items of a list or keys of a mapping must start at the same column."
    if "found undefined alias" in problem:
        return "A value starting with '*' is read as a reference to an anchor. Put the value in quotes."
    return "Check the indentation and quoting around this line."
