"""Static checks on challenge.yml: ctfcli spec, Galvanize fields, repo rules.

Nothing here runs Docker. Each check reports a Diagnostic with the line of
challenge.yml it is about, a code documented in docs/errors.md, and a hint.
"""

from __future__ import annotations

import difflib
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from . import dockerfile, dockerref
from . import galvanize as gz
from .config import Config
from .discovery import Challenge
from .flags import _CANDIDATE, FlagMatcher, _describe_gap
from .report import Reporter

# ctfcli challenge spec (ctfcli/spec/challenge-example.yml, ctfcli 0.1.x).
CTFCLI_KEYS = {
    "name", "author", "category", "description", "attribution", "value", "type", "extra",
    "image", "protocol", "host", "connection_info", "healthcheck", "solution", "attempts",
    "logic", "flags", "topics", "tags", "files", "hints", "requirements", "next",
    "scheduled_at", "module", "state", "version",
}
# Fields Galvanize/Zync read from the same file.
GALVANIZE_KEYS = {"playbook_name", "deploy_parameters"}
ALL_KEYS = CTFCLI_KEYS | GALVANIZE_KEYS

FLAG_TYPES = {"static", "regex"}
FLAG_DATA = {"case_sensitive", "case_insensitive", "", None}
SOLVER_CANDIDATES = ("solve.py", "solve.sh", "solve")


class Validator:
    def __init__(self, repo_root: Path, cfg: Config, reporter: Reporter):
        self.root = repo_root
        self.cfg = cfg
        self.r = reporter

    # ── helpers ───────────────────────────────────────────────────────────
    def _err(self, ch: Challenge, code: str, msg: str, *path: Any, hint: str = "", level: str = "error") -> None:
        fn = {"error": self.r.error, "warning": self.r.warning, "notice": self.r.notice}[level]
        fn(code, msg, hint=hint, file=ch.file, line=ch.line(*path) if path else ch.line(), challenge=ch.label)

    def _type_name(self, v: Any) -> str:
        return {bool: "true/false", int: "a number", float: "a decimal number", str: "text",
                list: "a list", dict: "a mapping", type(None): "empty"}.get(type(v), type(v).__name__)

    def _expect(self, ch: Challenge, key: str, value: Any, types: tuple, what: str, *path: Any) -> bool:
        if isinstance(value, bool) and bool not in types:
            ok = False
        else:
            ok = isinstance(value, types)
        if not ok:
            hint = ""
            if isinstance(value, bool) and str in types:
                hint = "YAML reads yes/no/on/off/true/false as booleans. Put the value in quotes."
            elif isinstance(value, (int, float)) and str in types:
                hint = "Put the value in quotes so YAML keeps it as text."
            elif isinstance(value, str) and int in types:
                hint = "Remove the quotes so YAML reads it as a number."
            self._err(ch, "E-TYPE", f"'{key}' must be {what}, but it is {self._type_name(value)} ({value!r:.60})",
                      *(path or (key,)), hint=hint)
        return ok

    # ── entry points ──────────────────────────────────────────────────────
    def check(self, ch: Challenge) -> None:
        if ch.load_error:
            e = ch.load_error
            self.r.error("E-YAML-SYNTAX", e.message, hint=e.hint, file=ch.file, line=e.line, challenge=ch.label)
            return
        if not isinstance(ch.loaded.data, dict):
            self._err(ch, "E-YAML-ROOT", "challenge.yml must be a YAML mapping (key: value lines)",
                      hint="Start from the example challenge.yml of this repository.")
            return
        for path, first, second in ch.loaded.duplicates:
            self.r.error("E-YAML-DUPLICATE-KEY",
                         f"'{'.'.join(map(str, path))}' is defined twice (lines {first} and {second}); YAML keeps only the last one",
                         hint="Delete or merge one of the two.", file=ch.file, line=second, challenge=ch.label)
        d = ch.data
        self._keys(ch, d)
        self._required(ch, d)
        self._scoring(ch, d)
        self._flags(ch, d)
        self._lists(ch, d)
        self._files(ch, d)
        self._hints(ch, d)
        self._misc(ch, d)
        self._deploy(ch, d)
        self._repo_rules(ch, d)
        self._placeholders(ch, d)
        self._ctfd_limits(ch, d)
        self._required_tags(ch, d)
        self._relative_links(ch, d)
        self._deployed_flags(ch, d)
        self._solution_flag(ch, d)
        self._dockerfiles(ch, d)

    def check_cross(self, everything: list[Challenge], selected: list[Challenge]) -> None:
        """Checks that need the whole repository (names, requirements)."""
        sel = {c.rel for c in selected}
        good = [c for c in everything if c.loaded and isinstance(c.loaded.data, dict) and c.name]
        by_name: dict[str, list[Challenge]] = {}
        for c in good:
            by_name.setdefault(c.name, []).append(c)
        for name, chs in by_name.items():
            if len(chs) > 1:
                for c in chs:
                    if c.rel in sel:
                        others = ", ".join(o.rel for o in chs if o is not c)
                        self._err(c, "E-DUPLICATE-NAME",
                                  f"another challenge is also named '{name}' ({others})", "name",
                                  hint="Challenge names must be unique across the whole event: CTFd and "
                                       "the deploy tooling look challenges up by name.")
        by_flag: dict[str, list[Challenge]] = {}
        for c in good:
            for f in _static_flags(c.data):
                by_flag.setdefault(f.lower(), []).append(c)
        for chs in by_flag.values():
            uniq = list({c.rel: c for c in chs}.values())
            if len(uniq) > 1:
                for c in uniq:
                    if c.rel in sel:
                        others = ", ".join(o.rel for o in uniq if o is not c)
                        self._err(c, "E-FLAG-DUPLICATE", f"one of its flags is also a flag of {others}", "flags",
                                  hint="Solving one challenge would also solve the other. Give each challenge its own flag "
                                       "(usually a copy-paste from another challenge or from the template).")
        known = set(by_name) | set(self.cfg.external_requirements)
        lower = {n.lower(): n for n in known}
        graph: dict[str, list[str]] = {}
        mandatory = [m for m in self.cfg.required_requirements if isinstance(m, str)]
        for c in good:
            reqs = _requirement_names(c.data.get("requirements"))
            graph[c.name] = [r for r in reqs if isinstance(r, str)]
            if c.rel not in sel:
                continue
            for m in mandatory:
                if c.name not in mandatory and m not in reqs:
                    self._err(c, "E-REQUIREMENT-MISSING", f"the challenge does not require '{m}', which every challenge must",
                              "requirements" if "requirements" in c.data else "name",
                              hint=f"Add it to the challenge's requirements:\nrequirements:\n  - {m}\n"
                                   "(required_requirements in .challenge-ci.yml)")
            for i, r in enumerate(reqs):
                if isinstance(r, int):
                    self._err(c, "W-REQUIREMENT-ID", f"requirement {r} is a CTFd challenge ID; IDs differ between CTFd instances",
                              "requirements", hint="Use the challenge name instead.", level="warning")
                    continue
                if r == c.name:
                    self._err(c, "E-REQUIREMENT-SELF", "the challenge requires itself", "requirements")
                elif r not in known:
                    close = lower.get(r.lower()) or _suggest(r, known)
                    hint = f"Did you mean '{close}'?" if close else (
                        "Requirements use the exact `name:` of another challenge. If it only exists in CTFd "
                        "(e.g. created by hand), add it to external_requirements in .challenge-ci.yml.")
                    self._err(c, "E-REQUIREMENT-UNKNOWN", f"requirement '{r}' is not the name of any challenge in this repository",
                              "requirements", hint=hint)
            nxt = c.data.get("next")
            if isinstance(nxt, str) and nxt not in known:
                self._err(c, "E-NEXT-UNKNOWN", f"next: '{nxt}' is not the name of any challenge in this repository", "next",
                          hint=f"Did you mean '{_suggest(nxt, known)}'?" if _suggest(nxt, known) else "")
        # cycles
        for cycle in _cycles(graph):
            for c in good:
                if c.name in cycle and c.rel in sel:
                    self._err(c, "E-REQUIREMENT-CYCLE", "requirements form a cycle: " + " → ".join(cycle + [cycle[0]]),
                              "requirements", hint="No challenge could ever be unlocked. Remove one of the requirements.")
                    break

    # ── individual checks ─────────────────────────────────────────────────
    def _keys(self, ch: Challenge, d: dict) -> None:
        for key in d:
            if key not in ALL_KEYS:
                sug = _suggest(str(key), ALL_KEYS)
                hint = f"Did you mean '{sug}'?" if sug else (
                    "Allowed keys are the ctfcli spec ones plus playbook_name and deploy_parameters. "
                    "Plugin-specific CTFd fields go under `extra:`.")
                if key in ("initial", "decay", "minimum", "function"):
                    hint = f"For dynamic scoring, put it under extra: (extra:\n  {key}: ...)."
                self._err(ch, "E-UNKNOWN-KEY", f"unknown key '{key}'", key, hint=hint)

    def _required(self, ch: Challenge, d: dict) -> None:
        for key in ("name", "author", "category", "description", "type"):
            if key not in d or d[key] in (None, ""):
                self._err(ch, "E-MISSING-FIELD", f"required field '{key}' is missing or empty",
                          hint=f"Add `{key}: ...` to challenge.yml.")
            elif key != "description":
                self._expect(ch, key, d[key], (str,), "text")
        if isinstance(d.get("description"), str) and not d["description"].strip():
            self._err(ch, "E-MISSING-FIELD", "description is empty", "description")
        name = d.get("name")
        if isinstance(name, str) and name != name.strip():
            self._err(ch, "E-NAME-WHITESPACE", "name has leading or trailing spaces", "name",
                      hint="Remove them; requirements and CTFd lookups compare names exactly.")
        t = d.get("type")
        if isinstance(t, str) and t and t not in self.cfg.allowed_types:
            sug = _suggest(t, self.cfg.allowed_types)
            self._err(ch, "E-TYPE-UNKNOWN", f"type '{t}' is not one of: {', '.join(self.cfg.allowed_types)}", "type",
                      hint=(f"Did you mean '{sug}'? " if sug else "") +
                           "Use `zync` for challenges that need a deployed instance, `standard` otherwise.")
        cat = d.get("category")
        if self.cfg.categories and isinstance(cat, str) and cat not in self.cfg.categories:
            self._err(ch, "E-CATEGORY", f"category '{cat}' is not an accepted category",
                      "category", hint="Use exactly one of: " + ", ".join(self.cfg.categories) +
                                       " (same spelling and case). Maintainers add a category with `extra_categories` in .challenge-ci.yml, "
                                       "or replace the list with `categories`.")

    def _scoring(self, ch: Challenge, d: dict) -> None:
        t = d.get("type")
        value = d.get("value")
        extra = d.get("extra")
        if extra is not None and not isinstance(extra, dict):
            self._expect(ch, "extra", extra, (dict,), "a mapping")
            extra = None
        extra = extra or {}
        if t == "dynamic":
            for k in ("initial", "decay", "minimum"):
                if k not in extra:
                    self._err(ch, "E-DYNAMIC-SCORING", f"dynamic challenges need extra.{k}", "extra" if extra else "type",
                              hint="extra:\n  initial: 500\n  decay: 15\n  minimum: 100")
                elif self._expect(ch, f"extra.{k}", extra[k], (int,), "a whole number", "extra", k) and extra[k] < 0:
                    self._err(ch, "E-DYNAMIC-SCORING", f"extra.{k} cannot be negative", "extra", k)
            fn = extra.get("function")
            if fn is not None and fn not in ("linear", "logarithmic"):
                self._err(ch, "E-DYNAMIC-SCORING", f"extra.function must be linear or logarithmic, got {fn!r}", "extra", "function")
            if isinstance(extra.get("initial"), int) and isinstance(extra.get("minimum"), int) and extra["minimum"] > extra["initial"]:
                self._err(ch, "E-DYNAMIC-SCORING", "extra.minimum is larger than extra.initial", "extra", "minimum")
        else:
            if value is None:
                self._err(ch, "E-MISSING-FIELD", "required field 'value' (points) is missing", hint="Add `value: 100` (or your event's default).")
            elif self._expect(ch, "value", value, (int,), "a whole number of points") and value < 0:
                self._err(ch, "E-TYPE", "value cannot be negative", "value")

    def _flags(self, ch: Challenge, d: dict) -> None:
        flags = d.get("flags")
        if flags is None or flags == []:
            self._err(ch, "E-NO-FLAG", "the challenge has no flags; nobody could solve it",
                      hint=f"Add:\nflags:\n  - {self.cfg.example_flag()}")
            return
        if not self._expect(ch, "flags", flags, (list,), "a list"):
            return
        for i, f in enumerate(flags):
            if isinstance(f, str):
                content, ftype, data = f, "static", "case_sensitive"
            elif isinstance(f, dict):
                unknown = set(f) - {"type", "content", "data"}
                if unknown:
                    self._err(ch, "E-FLAG", f"flags[{i}] has unknown key(s): {', '.join(sorted(map(str, unknown)))}",
                              "flags", i, hint="A flag mapping takes type (static|regex), content and data (case_sensitive|case_insensitive).")
                content, ftype, data = f.get("content"), f.get("type", "static"), f.get("data")
                if ftype not in FLAG_TYPES:
                    self._err(ch, "E-FLAG", f"flags[{i}].type must be static or regex, got {ftype!r}", "flags", i)
                    continue
                if data not in FLAG_DATA:
                    self._err(ch, "E-FLAG", f"flags[{i}].data must be case_sensitive or case_insensitive, got {data!r}", "flags", i)
            else:
                self._err(ch, "E-FLAG", f"flags[{i}] must be text or a mapping, got {self._type_name(f)}", "flags", i,
                          hint=f"If the flag contains characters YAML treats specially, quote it: - \"{self.cfg.example_flag()}\"")
                continue
            if not isinstance(content, str) or not content:
                self._err(ch, "E-FLAG", f"flags[{i}] has no content", "flags", i)
                continue
            if content != content.strip():
                self._err(ch, "E-FLAG-WHITESPACE", f"flags[{i}] starts or ends with whitespace; players will not type it",
                          "flags", i, hint="Remove the spaces/newline around the flag.")
            if ftype == "regex":
                try:
                    re.compile(content)
                except re.error as exc:
                    self._err(ch, "E-FLAG", f"flags[{i}] is not a valid regex: {exc}", "flags", i)
                continue
            if self.cfg.flag_format and not re.match(self.cfg.flag_format, content, re.IGNORECASE):
                self._err(ch, "E-FLAG-FORMAT", f"flags[{i}] does not match this event's flag format ({self.cfg.flag_format})",
                          "flags", i, level=self.cfg.flag_format_level,
                          hint=f"Flags of this repository must match the regex {self.cfg.flag_format} "
                               "(flag_format in .challenge-ci.yml).")

    def _lists(self, ch: Challenge, d: dict) -> None:
        for key in ("tags", "topics"):
            v = d.get(key)
            if v is None:
                continue
            if self._expect(ch, key, v, (list,), "a list"):
                for i, item in enumerate(v):
                    if not isinstance(item, str):
                        self._err(ch, "E-TYPE", f"{key}[{i}] must be text, got {self._type_name(item)} ({item!r:.40})", key, i,
                                  hint="Quote it.")
        reqs = d.get("requirements")
        if reqs is not None:
            if isinstance(reqs, dict):
                unknown = set(reqs) - {"prerequisites", "anonymize"}
                if unknown:
                    self._err(ch, "E-REQUIREMENTS", f"requirements has unknown key(s): {', '.join(sorted(unknown))}", "requirements",
                              hint="Use a list of names, or prerequisites: [...] with anonymize: true|false.")
                if not isinstance(reqs.get("prerequisites", []), list):
                    self._err(ch, "E-REQUIREMENTS", "requirements.prerequisites must be a list", "requirements")
                if "anonymize" in reqs and not isinstance(reqs["anonymize"], bool):
                    self._err(ch, "E-REQUIREMENTS", "requirements.anonymize must be true or false", "requirements")
            elif not isinstance(reqs, list):
                self._err(ch, "E-REQUIREMENTS", "requirements must be a list of challenge names", "requirements",
                          hint="requirements:\n  - Other challenge name")
            else:
                for i, r in enumerate(reqs):
                    if isinstance(r, bool) or not isinstance(r, (str, int)):
                        self._err(ch, "E-REQUIREMENTS", f"requirements[{i}] must be a challenge name", "requirements", i)

    def _files(self, ch: Challenge, d: dict) -> None:
        files = d.get("files")
        if files is None:
            return
        if not self._expect(ch, "files", files, (list,), "a list of paths"):
            return
        for i, f in enumerate(files):
            if not isinstance(f, str) or not f.strip():
                self._err(ch, "E-FILE", f"files[{i}] must be a path", "files", i)
                continue
            if f.startswith(("http://", "https://")):
                continue
            p = (ch.dir / f)
            if Path(f).is_absolute() or not _inside(p, ch.dir):
                self._err(ch, "E-FILE-OUTSIDE", f"files[{i}] '{f}' points outside the challenge directory", "files", i,
                          hint="Copy the file into the challenge directory and use a relative path.")
                continue
            if not p.exists():
                self._err(ch, "E-FILE-MISSING", f"files[{i}] '{f}' does not exist", "files", i,
                          hint=_missing_file_hint(ch.dir, f))
                continue
            if p.is_dir():
                self._err(ch, "E-FILE-DIR", f"files[{i}] '{f}' is a directory; CTFd only accepts files", "files", i,
                          hint="Zip the directory and list the archive instead.")
                continue
            rel_parts = [x.lower() for x in p.resolve().relative_to(ch.dir.resolve()).parts]
            if any(part in [s.lower() for s in self.cfg.solution_dirs] for part in rel_parts[:-1]):
                self._err(ch, "E-FILE-SOLUTION", f"files[{i}] '{f}' is inside a solution directory and would be given to players",
                          "files", i, hint="Players get every file listed here. Remove it, or move the handout out of the solution directory.")
            size = p.stat().st_size
            if size > 100 * 1024 * 1024:
                self._err(ch, "W-FILE-LARGE", f"files[{i}] '{f}' is {size // (1024 * 1024)} MB", "files", i, level="warning",
                          hint="Large handouts are slow to upload to CTFd and to download; consider hosting them elsewhere.")

    def _hints(self, ch: Challenge, d: dict) -> None:
        hints = d.get("hints")
        if hints is None:
            return
        if not self._expect(ch, "hints", hints, (list,), "a list"):
            return
        keys = {h.get("key") for h in hints if isinstance(h, dict) and h.get("key")}
        for i, h in enumerate(hints):
            if isinstance(h, str):
                continue
            if not isinstance(h, dict):
                self._err(ch, "E-HINT", f"hints[{i}] must be text or a mapping", "hints", i)
                continue
            unknown = set(h) - {"content", "cost", "title", "key", "requirements"}
            if unknown:
                self._err(ch, "E-HINT", f"hints[{i}] has unknown key(s): {', '.join(sorted(map(str, unknown)))}", "hints", i,
                          hint="A hint takes content, cost, title, key and requirements.")
            if not isinstance(h.get("content"), str) or not h.get("content"):
                self._err(ch, "E-HINT", f"hints[{i}] has no content", "hints", i)
            cost = h.get("cost", 0)
            if isinstance(cost, bool) or not isinstance(cost, int) or cost < 0:
                self._err(ch, "E-HINT", f"hints[{i}].cost must be a whole number ≥ 0, got {cost!r}", "hints", i)
            else:
                worth = d.get("value") if d.get("type") != "dynamic" else (d.get("extra") or {}).get("initial")
                if isinstance(worth, int) and not isinstance(worth, bool) and cost > worth:
                    self._err(ch, "W-HINT-COST", f"hints[{i}] costs {cost} points, more than the challenge is worth ({worth})",
                              "hints", i, level="warning", hint="Nobody gains anything by buying it; lower the cost.")
            for r in h.get("requirements") or []:
                if r not in keys:
                    self._err(ch, "E-HINT", f"hints[{i}] requires hint key '{r}', which no hint declares", "hints", i,
                              hint="Give the other hint `key: " + str(r) + "`.")

    def _misc(self, ch: Challenge, d: dict) -> None:
        if "attempts" in d and self._expect(ch, "attempts", d["attempts"], (int,), "a whole number") and d["attempts"] < 0:
            self._err(ch, "E-TYPE", "attempts cannot be negative (0 means unlimited)", "attempts")
        if "logic" in d and d["logic"] not in ("any", "all", "team"):
            self._err(ch, "E-ENUM", f"logic must be any, all or team, got {d['logic']!r}", "logic")
        if "state" in d and d["state"] not in ("hidden", "visible"):
            self._err(ch, "E-ENUM", f"state must be hidden or visible, got {d['state']!r}", "state")
        for key in ("connection_info", "attribution", "author", "module"):
            if key in d and d[key] is not None and key != "author":
                self._expect(ch, key, d[key], (str,), "text")
        sa = d.get("scheduled_at")
        if sa is not None:
            try:
                parsed = sa if isinstance(sa, datetime) else datetime.fromisoformat(str(sa))
                if parsed.tzinfo is None:
                    raise ValueError
            except ValueError:
                self._err(ch, "E-SCHEDULED-AT", f"scheduled_at must be an ISO 8601 date with a timezone, got {sa!r}", "scheduled_at",
                          hint='e.g. scheduled_at: "2026-06-15T14:00:00-04:00"')
        for key in ("healthcheck",):
            v = d.get(key)
            if v is None:
                continue
            if not self._expect(ch, key, v, (str,), "a path relative to challenge.yml"):
                continue
            p = ch.dir / v
            if not _inside(p, ch.dir) or not p.is_file():
                self._err(ch, "E-SOLVER-MISSING", f"{key}: '{v}' does not exist in the challenge directory", key,
                          hint=_missing_file_hint(ch.dir, v))
        sol = d.get("solution")
        if sol is not None:
            path = sol.get("path") if isinstance(sol, dict) else sol
            if not isinstance(path, str) or not (ch.dir / path).is_file():
                self._err(ch, "E-FILE-MISSING", f"solution: '{path}' does not exist", "solution",
                          hint=_missing_file_hint(ch.dir, str(path)))
            if isinstance(sol, dict) and sol.get("state") not in (None, "hidden", "visible", "solved"):
                self._err(ch, "E-ENUM", "solution.state must be hidden, visible or solved", "solution")
        if d.get("type") == "zync":
            for key in ("image", "protocol", "host"):
                if d.get(key) not in (None, ""):
                    self._err(ch, "W-CTFCLI-DEPLOY-FIELD",
                              f"top-level '{key}' is ctfcli's own deploy setting; Galvanize ignores it", key, level="warning",
                              hint="Instanced challenges are configured under deploy_parameters (e.g. deploy_parameters.image).")

    def _deploy(self, ch: Challenge, d: dict) -> None:
        t = d.get("type")
        params = d.get("deploy_parameters")
        if t != "zync":
            if params is not None or d.get("playbook_name"):
                self._err(ch, "W-DEPLOY-IGNORED", f"deploy_parameters/playbook_name are only used by type: zync, this challenge is '{t}'",
                          "deploy_parameters" if params is not None else "playbook_name", level="warning",
                          hint="Set `type: zync` if players need their own instance; otherwise remove these fields.")
            return
        if params is None:
            params = {}
            if not gz.find_compose_file(ch.dir):
                self._err(ch, "E-DEPLOY-MISSING", "type is zync but deploy_parameters is missing", "type",
                          hint="Add deploy_parameters (image, and published_ports for tcp or http_port for http).")
                return
        if not isinstance(params, dict):
            self._expect(ch, "deploy_parameters", params, (dict,), "a mapping")
            return
        known = gz.deploy_parameter_keys(self.cfg.galvanize_version)
        for key in params:
            if key in gz.VERSIONED_DEPLOY_PARAMETER_KEYS and key not in known:
                since = ".".join(map(str, gz.VERSIONED_DEPLOY_PARAMETER_KEYS[key]))
                self._err(ch, "E-UNKNOWN-DEPLOY-KEY", f"deploy_parameters.{key} needs Galvanize {since} or later; "
                          f"this repository deploys with {self.cfg.galvanize_version}", "deploy_parameters", key,
                          hint=f"Galvanize {self.cfg.galvanize_version} ignores it. Set galvanize_version: {since} (or later) in "
                               ".challenge-ci.yml if the event's instancer runs that version, or remove the key.")
            elif key not in known:
                sug = _suggest(str(key), known)
                self._err(ch, "E-UNKNOWN-DEPLOY-KEY", f"unknown deploy_parameters key '{key}'", "deploy_parameters", key,
                          hint=(f"Did you mean '{sug}'? " if sug else "") + "Known keys: " + ", ".join(sorted(known)))
        for flag in ("unique", "show_tcp_ports"):
            if flag in params and not isinstance(params[flag], bool):
                self._err(ch, "E-TYPE", f"deploy_parameters.{flag} must be true or false, got {params[flag]!r}", "deploy_parameters", flag,
                          hint="Galvanize treats anything but a real boolean as false. Remove the quotes.")
        if "instance_group" in params and (not isinstance(params["instance_group"], str) or not params["instance_group"].strip()):
            self._err(ch, "E-TYPE", f"deploy_parameters.instance_group must be a non-empty name, got {params['instance_group']!r}",
                      "deploy_parameters", "instance_group",
                      hint="Challenges with the same instance_group share one instance per team, e.g. instance_group: dna-visualizer")
        env = params.get("env")
        if env is not None:
            if not isinstance(env, dict):
                self._err(ch, "E-TYPE", "deploy_parameters.env must be a mapping of VARIABLE: value", "deploy_parameters", "env",
                          hint=f"env:\n  FLAG: {self.cfg.example_flag()}")
            else:
                for k, v in env.items():
                    if isinstance(v, (dict, list)):
                        self._err(ch, "E-TYPE", f"env.{k} must be a single value", "deploy_parameters", "env", k)
        rl = params.get("resource_limits")
        if rl is not None:
            if not isinstance(rl, dict):
                self._err(ch, "E-TYPE", "resource_limits must be a mapping (cpus, memory, pids_limit)", "deploy_parameters", "resource_limits")
            else:
                for k in rl:
                    if k not in gz.RESOURCE_LIMIT_KEYS:
                        self._err(ch, "E-UNKNOWN-DEPLOY-KEY", f"unknown resource_limits key '{k}'", "deploy_parameters", "resource_limits", k,
                                  hint="Known keys: cpus (\"0.5\"), memory (\"256m\"), pids_limit (100).")
                if "memory" in rl and not re.fullmatch(r"\d+(\.\d+)?[bkmgBKMG]?", str(rl["memory"])):
                    self._err(ch, "E-TYPE", f"resource_limits.memory {rl['memory']!r} is not a Docker size like 512m or 1g",
                              "deploy_parameters", "resource_limits", "memory")

        try:
            compose = gz.resolve_compose(ch.dir, params)
        except gz.GalvanizeError as e:
            self._err(ch, e.code, e.message, *(e.path or ("deploy_parameters",)), hint=e.hint)
            if e.code != "E-COMPOSE-INLINE-TYPE":
                return
            # Keep checking with what Galvanize actually falls back to.
            params = {k: v for k, v in params.items() if k != "compose_definition"}
            try:
                compose = gz.resolve_compose(ch.dir, params)
            except gz.GalvanizeError:
                return
        try:
            gz.parse_exposures(params)
        except gz.GalvanizeError as e:
            self._err(ch, e.code, e.message, *(e.path or ("deploy_parameters",)), hint=e.hint)
            return

        pb = gz.effective_playbook(d, compose)
        if not pb:
            self._err(ch, "E-PLAYBOOK-MISSING", "playbook_name is missing (and there is no compose file to default to custom_compose)",
                      "deploy_parameters", hint="Set playbook_name: tcp (netcat-style port), http (website) or custom_compose (several containers).")
            return
        if pb not in self.cfg.playbooks:
            sug = _suggest(pb, self.cfg.playbooks)
            self._err(ch, "E-PLAYBOOK", f"playbook_name '{pb}' is not one of: {', '.join(self.cfg.playbooks)}", "playbook_name",
                      hint=f"Did you mean '{sug}'?" if sug else "")
            return

        if pb in ("tcp", "http"):
            image = params.get("image")
            if not isinstance(image, str) or not image.strip():
                self._err(ch, "E-IMAGE-MISSING", f"the {pb} playbook needs deploy_parameters.image", "deploy_parameters",
                          hint="Set image to the tag of the image built from your Dockerfile, e.g. image: my-challenge "
                               "(CI and the deploy tooling build your Dockerfile with that tag).")
            else:
                self._image_name(ch, image, built=True, path=("deploy_parameters", "image"))
            if compose is not None and compose.file is not None:
                self._err(ch, "N-COMPOSE-BUILD-ONLY",
                          f"{compose.origin} is only used to build images: the {pb} playbook deploys the single image "
                          f"'{image}', so the rest of the compose file (ports, volumes, other services) is ignored during the event",
                          "playbook_name", level="notice")

        if pb == "tcp":
            ports = params.get("published_ports")
            if not ports:
                self._err(ch, "E-PORTS-MISSING", "the tcp playbook needs deploy_parameters.published_ports, otherwise the deployment fails",
                          "deploy_parameters", hint="List the port(s) your container listens on:\npublished_ports:\n  - 1337")
            elif not isinstance(ports, list):
                self._err(ch, "E-PORTS", "published_ports must be a list", "deploy_parameters", "published_ports",
                          hint="published_ports:\n  - 1337")
            else:
                for i, p in enumerate(ports):
                    try:
                        spec = gz.parse_port(p)
                    except ValueError as exc:
                        self._err(ch, "E-PORTS", f"published_ports[{i}] {exc}", "deploy_parameters", "published_ports", i,
                                  hint='Use 1337, "53/udp", "22/ssh" (protocol hint) or "8080:80" (host:container).')
                        continue
                    if spec.host_port is not None and not params.get("unique"):
                        self._err(ch, "E-PORTS-FIXED-HOST", f"published_ports[{i}] '{p}' fixes the host port, so a second team's instance "
                                  "could not start", "deploy_parameters", "published_ports", i,
                                  hint=f"Only give the container port ({spec.container_port}); Galvanize picks a free host port.")
        elif pb == "http":
            hp = params.get("http_port")
            if hp is not None and (isinstance(hp, bool) or not isinstance(hp, int) or not 1 <= hp <= 65535):
                self._err(ch, "E-TYPE", f"http_port must be a port number, got {hp!r}", "deploy_parameters", "http_port",
                          hint="The port your web server listens on inside the container (default 80).")
            if "published_ports" in params:
                self._err(ch, "W-PORTS-IGNORED", "published_ports is ignored by the http playbook (players reach the site over HTTPS)",
                          "deploy_parameters", "published_ports", level="warning",
                          hint="Use http_port for the port the web server listens on.")
        elif pb == "custom_compose":
            if compose is None:
                self._err(ch, "E-COMPOSE-MISSING", "the custom_compose playbook needs a compose file or compose_definition",
                          "playbook_name", hint="Put a compose.yaml (or docker-compose.yml) next to challenge.yml.")
                return
            self._compose_rules(ch, params, compose)
            for k in ("image", "published_ports", "http_port"):
                if k in params:
                    self._err(ch, "W-PORTS-IGNORED", f"deploy_parameters.{k} is ignored by the custom_compose playbook",
                              "deploy_parameters", k, level="warning",
                              hint="With custom_compose, images come from the compose file and players reach services through `expose`.")
            if params.get("env"):
                self._err(ch, "E-ENV-IGNORED", "deploy_parameters.env is ignored by the custom_compose playbook: "
                          "the containers never receive these variables", "deploy_parameters", "env",
                          hint="Set the variables in the compose definition, under the service's environment: "
                               "(e.g. the FLAG). Galvanize only passes env to the tcp and http playbooks.")

    def _compose_rules(self, ch: Challenge, params: dict, compose: gz.ComposeSource) -> None:
        services = compose.data["services"]
        exposures = gz.parse_exposures(params)
        cloc = None
        if compose.file is not None:
            from . import yamlloc
            try:
                cloc = yamlloc.load(compose.file)
            except yamlloc.YamlError:
                cloc = None

        def cerr(code: str, msg: str, *cpath: Any, hint: str = "", level: str = "error") -> None:
            if cloc is None:
                self._err(ch, code, f"{msg} (in {compose.origin})", "deploy_parameters", hint=hint, level=level)
                return
            fn = {"error": self.r.error, "warning": self.r.warning, "notice": self.r.notice}[level]
            fn(code, msg, hint=hint, file=compose.file, line=cloc.line(*cpath), challenge=ch.label)

        for exp in exposures:
            if exp.service not in services:
                sug = _suggest(exp.service, services)
                self._err(ch, "E-EXPOSE", f"expose references service '{exp.service}', which is not in {compose.origin}",
                          "deploy_parameters", "expose", hint=(f"Did you mean '{sug}'? " if sug else "") +
                          f"Services: {', '.join(services)}")
        for exp in exposures:
            svc = services.get(exp.service)
            if exp.type == "http" and isinstance(svc, dict) and "networks" not in svc and len(services) > 1:
                cerr("W-EXPOSE-DEFAULT-NETWORK", f"service '{exp.service}' is exposed over http but declares no networks: "
                     "Galvanize attaches it to the Traefik network only, so it loses the default network and cannot "
                     "reach the other services of the challenge", "services", exp.service,
                     level="warning", hint=f"Declare it explicitly so it keeps both:\n  {exp.service}:\n    networks: [default]\n"
                     "(Galvanize adds the Traefik network next to it.)")
        tcp = [e.service for e in exposures if e.type == "tcp"]
        supported = "show_tcp_ports" in gz.deploy_parameter_keys(self.cfg.galvanize_version)
        if tcp and any(e.type == "http" for e in exposures) and not (supported and params.get("show_tcp_ports") is True):
            if supported:
                fix = ("Add `show_tcp_ports: true` to deploy_parameters: Galvanize then lists the published tcp ports after "
                       "the websites.")
            else:
                fix = (f"Galvanize {self.cfg.galvanize_version} cannot list them. From Galvanize 0.7.5, `show_tcp_ports: true` "
                       "does (set galvanize_version in .challenge-ci.yml to the event's version); otherwise tell players the "
                       "port another way, or use a separate challenge for the tcp service.")
            self._err(ch, "W-TCP-HIDDEN", f"players will not see the tcp endpoint(s) of {', '.join(sorted(set(tcp)))}: with an http "
                      "endpoint, Galvanize lists only the websites in the connection info", "deploy_parameters", "expose",
                      level="warning", hint=fix)
        if not exposures:
            self._err(ch, "W-NO-EXPOSE", "no `expose` entry: Galvanize will not route any service to players",
                      "deploy_parameters", level="warning",
                      hint="Declare the player-facing service(s):\nexpose:\n  - service: web\n    port: 80\n    type: http")
        unique = bool(params.get("unique"))
        nets = compose.data.get("networks") or {}
        built_tags = self._built_tags(ch, params)
        for name, svc in services.items():
            if not isinstance(svc, dict):
                cerr("E-COMPOSE-INVALID", f"service '{name}' is empty or not a mapping", "services", name)
                continue
            if isinstance(svc.get("image"), str):
                why = self._image_problem(svc["image"], built="build" in svc)
                if why:
                    cerr("E-IMAGE-NAME", f"service '{name}': '{svc['image']}' is not a valid Docker image name: {why}",
                         "services", name, "image", hint=_IMAGE_HINT)
            if "image" not in svc and "build" in svc:
                tag = gz.injected_tag(ch.dir, name)
                cerr("W-COMPOSE-NO-IMAGE", f"service '{name}' has build: but no image:. Galvanize only receives the compose "
                          f"text, so it relies on the deploy tooling tagging it '{tag}'", "services", name, "build", level="warning",
                          hint=f"Add `image: {tag}` (or any name) next to build: so the built image and the deployed one match explicitly.")
            elif "image" not in svc:
                cerr("E-COMPOSE-NO-IMAGE", f"service '{name}' has neither image: nor build:", "services", name)
            if "container_name" in svc:
                cerr("E-COMPOSE-CONTAINER-NAME", f"service '{name}' sets container_name: '{svc['container_name']}'",
                     "services", name, "container_name", hint="Each team gets its own copy of the project; a fixed container name makes every "
                          "deployment after the first fail. Remove container_name.")
            for p in svc.get("ports") or []:
                if (isinstance(p, str) and p.count(":") >= 1) or (isinstance(p, dict) and p.get("published")):
                    cerr("E-PORTS-FIXED-HOST" if not unique else "W-PORTS-FIXED-HOST",
                              f"service '{name}' publishes a fixed host port ({p})", "services", name, "ports",
                              level="error" if not unique else "warning",
                              hint="Remove ports: and declare the service in deploy_parameters.expose (type tcp); "
                                   "Galvanize then publishes it on a free port.")
            labels = svc.get("labels") or {}
            text = " ".join(labels if isinstance(labels, list) else [f"{k}={v}" for k, v in labels.items()])
            if "traefik.http.routers." in text and "Host(" in text:
                cerr("W-COMPOSE-TRAEFIK-LABELS", f"service '{name}' hard-codes Traefik routing labels", "services", name, "labels",
                          level="warning", hint="A fixed Host() rule is shared by every team's instance. Remove the labels and "
                          "use expose (type: http): Galvanize generates a unique host per instance.")
            for vol in svc.get("volumes") or []:
                src = vol.get("source") if isinstance(vol, dict) else str(vol).split(":")[0]
                if (isinstance(src, str) and (src.startswith(".") or src.startswith("/"))
                        and not src.rstrip("/").endswith("docker.sock")):  # reported as E-COMPOSE-DANGEROUS
                    cerr("E-COMPOSE-BIND-MOUNT", f"service '{name}' mounts '{src}' from the host", "services", name, "volumes",
                              hint="Galvanize deploys only the compose text on the Docker host; your files are not there. "
                                   "COPY them into the image in the Dockerfile instead.")
            for problem, key in _dangerous_settings(svc):
                cerr("E-COMPOSE-DANGEROUS", f"service '{name}' {problem}", "services", name, key, hint=_DANGEROUS_HINT)
            caps = [str(c).upper().removeprefix("CAP_") for c in svc.get("cap_add") or []]
            mild = [c for c in caps if c not in _DANGEROUS_CAPS]
            if mild:
                cerr("W-COMPOSE-CAP-ADD", f"service '{name}' adds capabilities {', '.join(mild)}", "services", name, "cap_add",
                     level="warning", hint="Every added capability widens what a player who gets code execution can do on "
                     "the event host. Keep only what the challenge needs.")
        for kind in ("volumes", "networks"):
            for res_name, spec in (compose.data.get(kind) or {}).items():
                if isinstance(spec, dict) and spec.get("name") and not spec.get("external"):
                    cerr("W-COMPOSE-FIXED-NAME", f"{kind[:-1]} '{res_name}' has a fixed name ('{spec['name']}'), so every "
                         "team's instance would share it", kind, res_name, level="warning",
                         hint="Remove `name:`; Docker Compose then prefixes it with each instance's project name. "
                              "A shared volume leaks one team's state to the others.")
        for net, spec in nets.items():
            if isinstance(spec, dict) and spec.get("external") and net != self.cfg.traefik_network:
                cerr("W-COMPOSE-EXTERNAL-NETWORK", f"network '{net}' is external: it must already exist on the event's Docker host",
                     "networks", net, level="warning",
                          hint="Galvanize connects services to Traefik itself when they are listed in expose; drop the external network.")

    def _built_tags(self, ch: Challenge, params: dict) -> set[str]:
        """Image names this challenge builds itself (compose build: services, as challenges.sh tags them)."""
        explicit = params.get("compose_file")
        f = ch.dir / explicit if isinstance(explicit, str) and (ch.dir / explicit).is_file() else gz.find_compose_file(ch.dir)
        if f is None:
            return set()
        try:
            services = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("services") or {}
        except (yaml.YAMLError, AttributeError):
            return set()
        return {(svc.get("image") or gz.injected_tag(ch.dir, name)) for name, svc in services.items()
                if isinstance(svc, dict) and svc.get("build")}

    def _image_problem(self, image: str, built: bool) -> str | None:
        """Why `image` cannot be used, or None. `built`: challenges.sh builds and tags it."""
        why = dockerref.problem(image)
        if why is None and built and "@" in image:
            why = ("a digest (@sha256:...) cannot be used as a build tag; the deploy tooling builds this image "
                   "locally with `docker build -t`, so give it a plain name[:tag]")
        return why

    def _image_name(self, ch: Challenge, image: str, built: bool, path: tuple) -> None:
        why = self._image_problem(image, built)
        if why:
            self._err(ch, "E-IMAGE-NAME", f"'{image}' is not a valid Docker image name: {why}", *path, hint=_IMAGE_HINT)

    # ── template leftovers, CTFd limits, tags, links ──────────────────────
    def _text_fields(self, d: dict):
        """(path, text) of every player-visible text field."""
        for key in ("name", "author", "category", "description", "connection_info", "attribution"):
            if isinstance(d.get(key), str):
                yield (key,), d[key]
        for i, f in enumerate(d.get("flags") or []):
            content = f if isinstance(f, str) else (f.get("content") if isinstance(f, dict) else None)
            if isinstance(content, str):
                yield ("flags", i), content
        for key in ("tags", "topics"):
            for i, t in enumerate(d.get(key) or []):
                if isinstance(t, str):
                    yield (key, i), t
        for i, h in enumerate(d.get("hints") or []):
            if isinstance(h, str):
                yield ("hints", i), h
            elif isinstance(h, dict):
                for k in ("title", "content"):
                    if isinstance(h.get(k), str):
                        yield ("hints", i), h[k]

    def _placeholders(self, ch: Challenge, d: dict) -> None:
        if not self.cfg.placeholders:
            return
        rx = re.compile("|".join(rf"(?<!\w){re.escape(p)}(?!\w)" for p in self.cfg.placeholders), re.IGNORECASE)
        for path, text in self._text_fields(d):
            m = rx.search(text)
            if m:
                where = path[0] if len(path) == 1 else f"{path[0]}[{path[1]}]"
                self._err(ch, "E-PLACEHOLDER", f"{where} still contains template text: '{m.group(0)}'", *path,
                          hint="Replace the example content with this challenge's own. (The list of template "
                               "markers is `placeholders` in .challenge-ci.yml.)")

    def _ctfd_limits(self, ch: Challenge, d: dict) -> None:
        def over(text: Any, limit: int, what: str, *path: Any) -> None:
            if isinstance(text, str) and len(text) > limit:
                self._err(ch, "E-CTFD-LIMIT", f"{what} is {len(text)} characters long; CTFd stores at most {limit}", *path,
                          hint="CTFd would refuse the challenge when it is imported. Shorten it.")
        over(d.get("name"), 80, "name", "name")
        over(d.get("category"), 80, "category", "category")
        over(d.get("type"), 80, "type", "type")
        for i, t in enumerate(d.get("tags") or []):
            over(t, 80, f"tags[{i}]", "tags", i)
        for i, t in enumerate(d.get("topics") or []):
            over(t, 255, f"topics[{i}]", "topics", i)
        for i, h in enumerate(d.get("hints") or []):
            if isinstance(h, dict):
                over(h.get("title"), 80, f"hints[{i}].title", "hints", i)

    def _required_tags(self, ch: Challenge, d: dict) -> None:
        tags = [t for t in d.get("tags") or [] if isinstance(t, str)]
        for rule in self.cfg.required_tags or []:
            rx = re.compile(rule["pattern"])
            if any(rx.fullmatch(t.strip()) for t in tags):
                continue
            example = rule.get("example")
            prefix = (rule.get("prefix") or "").lower()
            near = [t for t in tags if prefix and t.strip().lower().startswith(prefix)]
            if near:
                self._err(ch, "E-TAG-MALFORMED", f"tag '{near[0]}' is not a valid {rule['name']}", "tags",
                          d["tags"].index(near[0]), hint=(f"Expected something like {example}. " if example else "")
                          + f"It must match {rule['pattern']}.")
            else:
                self._err(ch, "E-TAG-REQUIRED", f"no {rule['name']} tag", "tags" if "tags" in d else "name",
                          hint=(f"Add a tag such as {example} under tags:. " if example else f"Add a tag matching {rule['pattern']}. ")
                               + "This repository requires it (required_tags in .challenge-ci.yml).")

    _LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)|(?:src|href)\s*=\s*[\"']([^\"']+)", re.IGNORECASE)

    def _relative_links(self, ch: Challenge, d: dict) -> None:
        for path, text in self._text_fields(d):
            if path[0] not in ("description", "hints"):
                continue
            for m in self._LINK.finditer(text):
                url = m.group(1) or m.group(2)
                if re.match(r"^([a-z][a-z0-9+.-]*:|/|#|\{)", url, re.IGNORECASE):
                    continue
                self._err(ch, "W-RELATIVE-LINK", f"{path[0]} links to the relative path '{url}', which will not load in CTFd",
                          *path, level="warning",
                          hint="CTFd shows the description on its own pages, not next to your files. Use an absolute URL, "
                               "list the file under files: and point to it once uploaded, or a ctfcli media placeholder {media/...}.")

    # ── flags in what is deployed, and in the writeup ─────────────────────
    def _deployed_flags(self, ch: Challenge, d: dict) -> None:
        if d.get("type") != "zync" or not isinstance(d.get("deploy_parameters"), dict):
            return
        matcher = FlagMatcher.from_challenge(d)
        if not matcher.flags:
            return
        params = d["deploy_parameters"]
        try:
            compose = gz.resolve_compose(ch.dir, params)
        except gz.GalvanizeError:
            compose = None
        playbook = gz.effective_playbook(d, compose)
        overridden: set[str] = set()

        def check(value: Any, source: str, file: Path | None, line: int | None, from_file: bool = False) -> None:
            if not isinstance(value, str) or not value.strip() or "$" in value:
                return
            value = value.strip()
            if from_file and not _CANDIDATE.fullmatch(value):
                return  # not a flag at all (e.g. a decoy message)
            if matcher.check(value).ok:
                return
            statics = matcher.static_values()
            gap = (" (" + min((_describe_gap(value, f) for f in statics), key=len) + ")") if statics else ""
            if from_file:
                self.r.warning("W-FLAG-FILE-MISMATCH", f"{source} holds a flag that is not in challenge.yml{gap}",
                               hint="Fine if it is a decoy on purpose; otherwise the deployed challenge serves another "
                                    "flag than the one CTFd accepts. (The real flag is not shown here.)",
                               file=file or ch.file, line=line, challenge=ch.label)
                return
            self.r.error("E-FLAG-MISMATCH", f"{source} sets a flag that is not in challenge.yml{gap}",
                         hint="The deployed challenge would serve another flag than the one CTFd accepts. "
                              "Make them identical (the real flag is not shown here).",
                         file=file or ch.file, line=line, challenge=ch.label)

        if playbook in ("tcp", "http"):
            env = params.get("env") if isinstance(params.get("env"), dict) else {}
            for k, v in env.items():
                if _FLAG_VAR.fullmatch(str(k)):
                    overridden.add(str(k))
                    check(None if v is None else str(v), f"deploy_parameters.env.{k}", None, ch.line("deploy_parameters", "env", k))
        elif playbook == "custom_compose" and compose is not None:
            for name, svc in (compose.data.get("services") or {}).items():
                for k, v in _compose_env(svc).items():
                    if _FLAG_VAR.fullmatch(k):
                        overridden.add(k)
                        check(v, f"service '{name}' environment {k}", compose.file,
                              None if compose.file else ch.line("deploy_parameters", "compose_definition"))
        for dockerfile_path, context in self._built_dockerfiles(ch, params):
            instrs = dockerfile.parse(dockerfile_path)
            for k, v, line in dockerfile.env_values(instrs):
                if _FLAG_VAR.fullmatch(k) and k not in overridden:
                    check(v, f"{dockerfile_path.name} {k}", dockerfile_path, line)
            for copied in dockerfile.copied_sources(instrs, context):
                for f in _flag_files(copied.source):
                    try:
                        content = f.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    if content.strip() and len(content) < 4096:
                        check(content, f"{f.relative_to(ch.dir) if _inside(f, ch.dir) else f.name} (copied into the image)",
                              f, 1, from_file=True)

    def _solution_flag(self, ch: Challenge, d: dict) -> None:
        matcher = FlagMatcher.from_challenge(d)
        if not matcher.flags:
            return
        writeup = next((ch.dir / p for p in ("solution/README.md", "solution.md", "solutions/README.md", "writeup/README.md",
                                             "SOLUTION.md", "SOLUTIONS.md") if (ch.dir / p).is_file()), None)
        if writeup is None:
            return
        text = writeup.read_text(encoding="utf-8", errors="replace")
        found = _CANDIDATE.findall(text)
        if any(matcher.check(f).ok for f in found) or any(f.lower() in text.lower() for f in matcher.static_values()):
            return
        if found:
            self.r.warning("W-SOLUTION-FLAG", f"{writeup.relative_to(ch.dir)} gives a flag that is not in challenge.yml",
                           hint="The writeup is handed to players after the event; make its flag the real one.",
                           file=writeup, challenge=ch.label)

    # ── Dockerfiles and scripts ───────────────────────────────────────────
    def _built_dockerfiles(self, ch: Challenge, params: dict) -> list[tuple[Path, Path]]:
        """(Dockerfile, build context) of every image built for this challenge, like challenges.sh."""
        compose_file = None
        explicit = params.get("compose_file")
        if isinstance(explicit, str) and (ch.dir / explicit).is_file():
            compose_file = ch.dir / explicit
        else:
            compose_file = gz.find_compose_file(ch.dir)
        out = []
        if compose_file is not None:
            try:
                services = (yaml.safe_load(compose_file.read_text(encoding="utf-8")) or {}).get("services") or {}
            except (yaml.YAMLError, AttributeError):
                services = {}
            for svc in services.values() if isinstance(services, dict) else []:
                build = svc.get("build") if isinstance(svc, dict) else None
                if isinstance(build, str):
                    ctx, df = compose_file.parent / build, "Dockerfile"
                elif isinstance(build, dict):
                    ctx, df = compose_file.parent / str(build.get("context", ".")), str(build.get("dockerfile", "Dockerfile"))
                else:
                    continue
                if (ctx / df).is_file():
                    out.append((ctx / df, ctx))
            if out:
                return out
        for name in ["Dockerfile"] + sorted(p.name for p in ch.dir.glob("[Dd]ockerfile*")):
            if (ch.dir / name).is_file():
                return [(ch.dir / name, ch.dir)]
        return []

    def _dockerfiles(self, ch: Challenge, d: dict) -> None:
        params = d.get("deploy_parameters") if isinstance(d.get("deploy_parameters"), dict) else {}
        targets = self._built_dockerfiles(ch, params) if d.get("type") == "zync" else []
        solver = solver_path(ch)
        if solver is not None and (solver.parent / "Dockerfile").is_file():
            targets.append((solver.parent / "Dockerfile", solver.parent))
        scripts: dict[Path, None] = {}
        for df, ctx in targets:
            instrs = dockerfile.parse(df)
            for base in dockerfile.base_images(instrs):
                if dockerfile.unpinned(base.image):
                    self.r.warning("W-BASE-UNPINNED", f"FROM {base.image} has no fixed tag",
                                   hint=_UNPINNED_HINT, file=df, line=base.line, challenge=ch.label)
            copied = dockerfile.copied_sources(instrs, ctx)
            files = [f for c in copied for f in _walk_files(c.source)]
            for f in files:
                if _is_script(f):
                    scripts[f] = None
            run = dockerfile.run_text(instrs)
            for prog, line in dockerfile.entry_programs(instrs):
                base = prog.rsplit("/", 1)[-1]
                match = next((f for f in files if f.name == base), None)
                if match is None or os.access(match, os.X_OK) or _git_executable(match):
                    continue
                if re.search(rf"chmod\b[^\n;&|]*({re.escape(base)}|\+x\s+\S*/\s*$|-R)", run):
                    continue
                self.r.error("E-SCRIPT-NOT-EXECUTABLE", f"{df.name} starts {prog}, but {match.relative_to(ch.dir) if _inside(match, ch.dir) else match.name} is not executable",
                             hint=f"The container would fail with 'permission denied'. Run `git update-index --chmod=+x "
                                  f"{match.relative_to(ch.dir) if _inside(match, ch.dir) else match.name}` and commit, or add "
                                  f"`RUN chmod +x {prog}` to the Dockerfile.", file=df, line=line, challenge=ch.label)
        if solver is not None and _is_script(solver):
            scripts[solver] = None
        for f in scripts:
            line = _crlf_line(f)
            if line:
                self.r.error("E-SCRIPT-CRLF", f"{f.relative_to(ch.dir) if _inside(f, ch.dir) else f.name} has Windows (CRLF) line endings",
                             hint="On Linux it fails with errors like 'bad interpreter: /bin/bash^M' or \"$'\\r': command not found\". "
                                  "Convert it to LF (e.g. `dos2unix`, or your editor's line-ending setting) and consider "
                                  "a .gitattributes rule such as `*.sh text eol=lf`.",
                             file=f, line=line, challenge=ch.label)

    def _repo_rules(self, ch: Challenge, d: dict) -> None:
        for pattern in self.cfg.required_files:
            alternatives = [a.strip() for a in pattern.split("|")]
            if not any(list(ch.dir.glob(a)) for a in alternatives):
                self._err(ch, "E-REQUIRED-FILE", f"missing required file: {' or '.join(alternatives)}",
                          hint="This repository requires it for every challenge (see required_files in .challenge-ci.yml).")
        if self.cfg.require_solver != "off" and not solver_path(ch):
            self._err(ch, "E-SOLVER-REQUIRED", "no solver script found", level=self.cfg.require_solver,
                      hint="Add solution/solve.py (see the solver spec) or set healthcheck: in challenge.yml.")


# ── helpers ──────────────────────────────────────────────────────────────────

_FLAG_VAR = re.compile(r"(CTF_)?FLAG(_?\d+)?", re.IGNORECASE)
_FLAG_FILE_NAMES = {"flag", "flag.txt"}
_DANGEROUS_CAPS = {"ALL", "SYS_ADMIN", "SYS_MODULE", "SYS_RAWIO", "SYS_PTRACE", "SYS_BOOT", "SYS_TIME",
                   "NET_ADMIN", "DAC_READ_SEARCH", "MAC_ADMIN", "MAC_OVERRIDE", "BPF", "PERFMON"}
_DANGEROUS_HINT = ("Every team's instances share the event's Docker host: this lets a player who gets code execution in the "
                   "container take over or spy on the host and the other teams. Remove it. If the challenge truly needs it "
                   "(e.g. a jail built on nsjail), a maintainer can accept it for this challenge with "
                   "`overrides: {<challenge dir>: {allow: [E-COMPOSE-DANGEROUS]}}` in .challenge-ci.yml.")
_UNPINNED_HINT = ("Without a fixed tag the image can change between this check and the event (the deploy tooling rebuilds "
                  "everything on the event host). Pin a version, e.g. python:3.12-slim instead of python or python:latest.")


def _dangerous_settings(svc: dict) -> list[tuple[str, str]]:
    out = []
    if svc.get("privileged") is True:
        out.append(("runs privileged (privileged: true)", "privileged"))
    for key in ("network_mode", "pid", "ipc", "uts", "userns_mode", "cgroup"):
        if str(svc.get(key, "")).lower() == "host":
            out.append((f"shares the host's namespace ({key}: host)", key))
    if svc.get("devices"):
        out.append(("gets host devices (devices:)", "devices"))
    caps = [str(c).upper().removeprefix("CAP_") for c in svc.get("cap_add") or []]
    bad = [c for c in caps if c in _DANGEROUS_CAPS]
    if bad:
        out.append((f"adds dangerous capabilities: {', '.join(bad)}", "cap_add"))
    for opt in svc.get("security_opt") or []:
        o = str(opt).lower().replace(":", "=")
        if o in ("seccomp=unconfined", "apparmor=unconfined", "label=disable", "systempaths=unconfined"):
            out.append((f"disables a kernel protection (security_opt: {opt})", "security_opt"))
    for vol in svc.get("volumes") or []:
        src = vol.get("source") if isinstance(vol, dict) else str(vol).split(":")[0]
        if isinstance(src, str) and src.rstrip("/").endswith("docker.sock"):
            out.append(("mounts the Docker socket (full control of the host)", "volumes"))
    return out


def _compose_env(svc: Any) -> dict[str, str]:
    env = svc.get("environment") if isinstance(svc, dict) else None
    if isinstance(env, dict):
        return {str(k): ("" if v is None else str(v)) for k, v in env.items()}
    if isinstance(env, list):
        return {str(e).split("=", 1)[0]: str(e).split("=", 1)[1] for e in env if "=" in str(e)}
    return {}


def _static_flags(d: dict) -> list[str]:
    out = []
    for f in d.get("flags") or []:
        if isinstance(f, str):
            out.append(f.strip())
        elif isinstance(f, dict) and f.get("type", "static") == "static" and isinstance(f.get("content"), str):
            out.append(f["content"].strip())
    return [f for f in out if f]


def _walk_files(p: Path, limit: int = 2000) -> list[Path]:
    if p.is_file():
        return [p]
    out = []
    for f in p.rglob("*"):
        if ".git" in f.parts or "node_modules" in f.parts:
            continue
        if f.is_file():
            out.append(f)
            if len(out) >= limit:
                break
    return out


def _flag_files(p: Path) -> list[Path]:
    return [f for f in _walk_files(p) if f.name.lower() in _FLAG_FILE_NAMES]


def _is_script(f: Path) -> bool:
    if f.suffix in (".sh", ".bash"):
        return True
    try:
        with open(f, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def _crlf_line(f: Path) -> int | None:
    try:
        data = f.read_bytes()[:1_000_000]
    except OSError:
        return None
    idx = data.find(b"\r\n")
    return data.count(b"\n", 0, idx) + 1 if idx >= 0 else None


def _git_executable(f: Path) -> bool:
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(f.parent), "ls-files", "-s", "--", f.name],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return out.startswith("100755")


_IMAGE_HINT = ("Image names are lower case: letters, digits and '.', '_', '-' between them, parts separated by '/', "
               "then an optional :tag (e.g. my-challenge, my-challenge:v2, ghcr.io/org/my-challenge:latest). "
               "The deploy tooling builds it locally under exactly this name.")

def solver_path(ch: Challenge) -> Path | None:
    hc = ch.data.get("healthcheck")
    if isinstance(hc, str) and (ch.dir / hc).is_file():
        return ch.dir / hc
    for d in ("solution", "solutions", "writeup"):
        for name in SOLVER_CANDIDATES:
            p = ch.dir / d / name
            if p.is_file():
                return p
    return None


def _requirement_names(reqs: Any) -> list:
    if isinstance(reqs, dict):
        reqs = reqs.get("prerequisites") or []
    if not isinstance(reqs, list):
        return []
    return [r for r in reqs if isinstance(r, (str, int)) and not isinstance(r, bool)]


def _suggest(word: str, options) -> str | None:
    m = difflib.get_close_matches(word, list(options), n=1, cutoff=0.6)
    return m[0] if m else None


def _inside(p: Path, base: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _missing_file_hint(base: Path, rel: str) -> str:
    import subprocess
    try:
        ignored = subprocess.run(["git", "-C", str(base), "check-ignore", "-v", rel], capture_output=True, text=True)
        if ignored.returncode == 0 and ignored.stdout.strip():
            rule = ignored.stdout.split("\t")[0]
            return (f"The file is excluded by a .gitignore rule ({rule}), so it was never committed. "
                    f"Force-add it with `git add -f {rel}` or change the rule.")
    except OSError:
        pass
    target = Path(rel).name.lower()
    found = [p for p in base.rglob("*") if p.is_file() and p.name.lower() == target]
    if found:
        return "Paths are relative to challenge.yml and case-sensitive. Found: " + ", ".join(
            str(p.relative_to(base)) for p in found[:3])
    return "Paths are relative to the directory holding challenge.yml (and case-sensitive on the servers)."


def _cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    seen: set[str] = set()
    out: list[list[str]] = []
    stack: list[str] = []
    on_stack: set[str] = set()

    def visit(n: str) -> None:
        seen.add(n)
        stack.append(n)
        on_stack.add(n)
        for m in graph.get(n, []):
            if m in on_stack:
                out.append(stack[stack.index(m):])
            elif m not in seen and m in graph:
                visit(m)
        stack.pop()
        on_stack.discard(n)

    for n in sorted(graph):
        if n not in seen:
            visit(n)
    return out
