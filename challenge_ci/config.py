"""Per-repository settings, read from .challenge-ci.yml at the repository root.

Nothing about a specific challenge or event is hard-coded in the pipeline:
anything that differs between events (flag format, categories, where the
challenges live, production resource limits...) is set here by the challenge
repository. Every key is optional.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import yamlloc

CONFIG_NAMES = (".challenge-ci.yml", ".challenge-ci.yaml")

DEFAULT_IGNORE = [
    # Galvanize never indexes directories named "example" (and challenges.sh
    # skips them), so they are not challenges.
    "**/example/**",
    "example/**",
    ".git/**",
    ".github/**",
    # where the reusable workflow checks out challenge-ci itself
    ".challenge-ci-tool/**",
    "**/node_modules/**",
]


# Accepted categories when a repository sets none: the names used by the
# released PolyPwn challenge repositories (2025 and 2026). A repository
# replaces them with `categories:` in .challenge-ci.yml, or turns the check
# off with `categories: null`.
DEFAULT_CATEGORIES = [
    "AI", "Cryptography", "Forensic", "Misc", "Network", "OSINT", "Programming",
    "Pwn", "Radiofrequency", "Reverse", "Stegano", "Video Games", "Web",
]


@dataclass
class Timeouts:
    build: int = 1200     # seconds for all image builds of one challenge
    startup: int = 90     # seconds for containers to run and ports to open
    solve: int = 300      # seconds per solver attempt


@dataclass
class Config:
    path: Path | None = None
    challenges_root: str = "."
    ignore: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE))
    # Regex every static flag must match (Python syntax, searched from the
    # start, case-insensitive). None disables the check.
    flag_format: str | None = None
    flag_format_level: str = "error"
    categories: list[str] | None = field(default_factory=lambda: list(DEFAULT_CATEGORIES))
    # Added to `categories` (the default list, or the repository's own).
    extra_categories: list[str] = field(default_factory=list)
    allowed_types: list[str] = field(default_factory=lambda: ["standard", "dynamic", "zync"])
    playbooks: list[str] = field(default_factory=lambda: ["tcp", "http", "custom_compose"])
    # Challenge names that exist in CTFd but not in this repository (e.g. a
    # "Rules" challenge created by hand), so requirements on them are fine.
    external_requirements: list[str] = field(default_factory=list)
    # Files every challenge directory must contain (relative paths, globs ok;
    # use "a|b" for "a or b").
    required_files: list[str] = field(default_factory=list)
    # Directories whose content must never be handed out through `files:`.
    solution_dirs: list[str] = field(default_factory=lambda: ["solution", "solutions", "writeup", "solve"])
    require_solver: str = "off"  # off | warning | error
    # Resource limits Galvanize applies by default in production
    # (instancer.resource_limits in its config.yaml), applied in CI too so a
    # challenge that needs more memory fails here rather than during the event.
    default_resource_limits: dict[str, Any] = field(default_factory=dict)
    traefik_network: str | None = None
    timeouts: Timeouts = field(default_factory=Timeouts)
    solve_attempts: int = 1
    mask_flags: bool = True
    solver_image: str | None = None
    # Per-challenge overrides, keyed by the challenge path relative to the
    # repository root (globs ok): {"web/catlab1": {"timeouts": {"startup": 180}, "skip": ["solve"]}}
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)

    def is_ignored(self, rel_path: str) -> bool:
        rel_path = rel_path.strip("/")
        for pattern in self.ignore:
            if fnmatch.fnmatch(rel_path, pattern) or fnmatch.fnmatch(rel_path + "/", pattern):
                return True
            # "foo/**" also matches "foo" itself
            if pattern.endswith("/**") and fnmatch.fnmatch(rel_path, pattern[:-3]):
                return True
        return False

    def override_for(self, rel_dir: str) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for pattern, values in self.overrides.items():
            if fnmatch.fnmatch(rel_dir, pattern.strip("/")):
                merged.update(values or {})
        return merged

    def timeouts_for(self, rel_dir: str) -> Timeouts:
        t = Timeouts(**vars(self.timeouts))
        for k, v in (self.override_for(rel_dir).get("timeouts") or {}).items():
            if hasattr(t, k):
                setattr(t, k, int(v))
        return t

    def skipped_stages(self, rel_dir: str) -> set[str]:
        return set(self.override_for(rel_dir).get("skip") or [])


class ConfigError(Exception):
    def __init__(self, message: str, path: Path | None = None, line: int | None = None):
        super().__init__(message)
        self.path = path
        self.line = line


_LIST_KEYS = {"ignore", "categories", "extra_categories", "allowed_types", "playbooks", "external_requirements",
              "required_files", "solution_dirs"}


def load(repo_root: Path, explicit: str | None = None) -> Config:
    candidates = [repo_root / explicit] if explicit else [repo_root / n for n in CONFIG_NAMES]
    for candidate in candidates:
        if candidate.is_file():
            return _parse(candidate)
    if explicit:
        raise ConfigError(f"config file {explicit} not found", repo_root / explicit)
    return Config()


def _parse(path: Path) -> Config:
    try:
        loaded = yamlloc.load(path)
    except yamlloc.YamlError as exc:
        raise ConfigError(f"{exc.message}. {exc.hint}", path, exc.line) from exc
    raw = loaded.data or {}
    if not isinstance(raw, dict):
        raise ConfigError("the config file must be a YAML mapping", path, 1)

    cfg = Config(path=path)
    known = set(vars(cfg)) - {"path"}
    for key, value in raw.items():
        line = loaded.line(key)
        if key not in known:
            raise ConfigError(f"unknown setting '{key}' (known: {', '.join(sorted(known))})", path, line)
        if key in _LIST_KEYS:
            if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                raise ConfigError(f"'{key}' must be a list of strings", path, line)
        if key == "ignore":
            value = list(DEFAULT_IGNORE) + list(value or [])
        elif key == "timeouts":
            if not isinstance(value, dict):
                raise ConfigError("'timeouts' must be a mapping (build/startup/solve: seconds)", path, line)
            t = Timeouts()
            for tk, tv in value.items():
                if not hasattr(t, tk) or not isinstance(tv, int) or tv <= 0:
                    raise ConfigError(f"timeouts.{tk}: expected one of build/startup/solve with a positive integer", path, loaded.line(key, tk))
                setattr(t, tk, tv)
            value = t
        elif key in ("flag_format_level", "require_solver"):
            allowed = ("error", "warning") if key == "flag_format_level" else ("off", "warning", "error")
            if value not in allowed:
                raise ConfigError(f"'{key}' must be one of {', '.join(allowed)}", path, line)
        elif key == "flag_format" and value is not None:
            import re
            try:
                re.compile(value)
            except re.error as exc:
                raise ConfigError(f"flag_format is not a valid regex: {exc}", path, line) from exc
        elif key == "overrides":
            _check_overrides(value, path, loaded)
        setattr(cfg, key, value)
    if cfg.extra_categories:
        if cfg.categories is None:
            raise ConfigError("extra_categories has no effect with `categories: null` (the category check is off)",
                              path, loaded.line("extra_categories"))
        cfg.categories = list(dict.fromkeys(cfg.categories + cfg.extra_categories))
    return cfg


_OVERRIDE_KEYS = {"timeouts", "skip", "solve_attempts"}
_STAGES = {"build", "deploy", "solve"}


def _check_overrides(value: Any, path: Path, loaded) -> None:
    if not isinstance(value, dict):
        raise ConfigError("'overrides' must map challenge paths to settings", path, loaded.line("overrides"))
    for pattern, settings in value.items():
        line = loaded.line("overrides", pattern)
        if not isinstance(settings, dict):
            raise ConfigError(f"overrides.{pattern} must be a mapping of settings", path, line)
        unknown = set(settings) - _OVERRIDE_KEYS
        if unknown:
            raise ConfigError(f"overrides.{pattern}: unknown setting(s) {', '.join(sorted(map(str, unknown)))} "
                              f"(per-challenge settings: {', '.join(sorted(_OVERRIDE_KEYS))})", path, line)
        skip = settings.get("skip") or []
        if not isinstance(skip, list) or set(skip) - _STAGES:
            raise ConfigError(f"overrides.{pattern}.skip must be a list of build, deploy, solve", path, line)
        for k, v in (settings.get("timeouts") or {}).items():
            if k not in ("build", "startup", "solve") or not isinstance(v, int) or v <= 0:
                raise ConfigError(f"overrides.{pattern}.timeouts.{k}: expected build/startup/solve with a positive integer",
                                  path, line)
        sa = settings.get("solve_attempts")
        if sa is not None and (not isinstance(sa, int) or sa < 1):
            raise ConfigError(f"overrides.{pattern}.solve_attempts must be a whole number ≥ 1", path, line)
