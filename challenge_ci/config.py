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


# Text left over from the example challenges of the PolyPwn repositories,
# plus generic markers. Found (case-insensitive) in any text field of
# challenge.yml, they mean the template was not filled in.
DEFAULT_PLACEHOLDERS = [
    "Nom du défi", "Auteur·e", "ch4nge-m3", "si nécessaire",
    "Cryptographie/Misc/OSINT", "crypto/misc/osint", "facile/moyen/dur",
    "Êtes-vous tannés de vous rendre", "Are you tired of making your way to a ride",
    "FIXME", "lorem ipsum", "changeme",
]

# Tags every challenge must have: the CFSS difficulty estimate CONTRIBUTING
# asks for, written like CFSS:0.3/TS:I/E:M/HSFC:N=4-7.
DEFAULT_REQUIRED_TAGS = [
    {
        "name": "CFSS score",
        "pattern": r"^CFSS:\d+(\.\d+)?/TS:[A-Z]/E:[A-Z]/HSFC:[YN]=\d+-\d+$",
        "example": "CFSS:0.3/TS:I/E:M/HSFC:N=4-7",
        "prefix": "CFSS",
    },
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
    # Challenges every other challenge must list in `requirements` (e.g. a
    # "Rules" challenge players solve first). The challenges named here are
    # exempt from it.
    required_requirements: list[str] = field(default_factory=list)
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
    placeholders: list[str] | None = field(default_factory=lambda: list(DEFAULT_PLACEHOLDERS))
    # Each entry: name, pattern (regex a tag must fully match), optional
    # example and prefix (a tag starting with the prefix but not matching is
    # reported as malformed).
    required_tags: list[dict[str, str]] | None = field(default_factory=lambda: [dict(t) for t in DEFAULT_REQUIRED_TAGS])
    # Teams playing the event: the runtime stage projects each instanced
    # challenge's footprint for this many instances.
    expected_teams: int | None = None
    # Per-instance limits that raise a warning: memory ("256m"), cpu (cores,
    # e.g. 0.5), image_size ("1g", all images of the challenge), startup (seconds).
    budgets: dict[str, Any] = field(default_factory=dict)
    # How challenges are deployed: "galvanize" runs the real Galvanize at
    # galvanize_version (its own parser, playbooks and connection info, with
    # Traefik in front, as during the event); "emulated" renders the compose
    # project in Python (no Galvanize, no Traefik).
    deploy_engine: str = "galvanize"
    galvanize_version: str = "0.7.4"
    galvanize_image: str = "ghcr.io/28pollux28/galvanize"
    traefik_image: str = "traefik:v3.7"
    # Scheduled runs (the caller workflow's daily cron) re-check every
    # challenge once every this many days; 0 or null turns them off.
    scheduled_rerun_days: int | None = 7
    # Per-challenge overrides, keyed by the challenge path relative to the
    # repository root (globs ok): {"web/catlab1": {"timeouts": {"startup": 180}, "skip": ["solve"]}}
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)

    def example_flag(self, inner: str = "...") -> str:
        """A sample flag for hints: the flag_format's literal prefix if it has one (^ctf\\{ -> ctf{...}), else flag{...}."""
        import re
        m = re.match(r"^\^?([A-Za-z0-9_\-]+)\\\{", self.flag_format or "")
        return f"{m.group(1) if m else 'flag'}{{{inner}}}"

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
              "required_requirements", "required_files", "solution_dirs", "placeholders"}


def load(repo_root: Path, explicit: str | None = None) -> Config:
    candidates = [repo_root / explicit] if explicit else [repo_root / n for n in CONFIG_NAMES]
    for candidate in candidates:
        if candidate.is_file():
            return _env_overrides(_parse(candidate))
    if explicit:
        raise ConfigError(f"config file {explicit} not found", repo_root / explicit)
    return _env_overrides(Config())


def _env_overrides(cfg: Config) -> Config:
    """Environment variables set by workflow inputs (or by hand) win over the file."""
    import os
    if os.environ.get("CHALLENGE_CI_GALVANIZE_VERSION"):
        cfg.galvanize_version = os.environ["CHALLENGE_CI_GALVANIZE_VERSION"].lstrip("v")
    if os.environ.get("CHALLENGE_CI_DEPLOY_ENGINE") in ("galvanize", "emulated"):
        cfg.deploy_engine = os.environ["CHALLENGE_CI_DEPLOY_ENGINE"]
    return cfg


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
        elif key == "required_tags" and value is not None:
            _check_required_tags(value, path, loaded)
        elif key == "expected_teams" and value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
            raise ConfigError("expected_teams must be a whole number ≥ 1", path, line)
        elif key == "budgets":
            _check_budgets(value, path, loaded)
        elif key == "deploy_engine" and value not in ("galvanize", "emulated"):
            raise ConfigError("deploy_engine must be galvanize or emulated", path, line)
        elif key in ("galvanize_version", "galvanize_image", "traefik_image") and (not isinstance(value, str) or not value.strip()):
            raise ConfigError(f"{key} must be a non-empty string", path, line)
        elif key == "galvanize_version" and value.startswith("v"):
            raise ConfigError("galvanize_version is the image tag, without the v (e.g. 0.7.4)", path, line)
        elif key == "scheduled_rerun_days" and value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ConfigError("scheduled_rerun_days must be a whole number of days (0 or null: never)", path, line)
        setattr(cfg, key, value)
    if cfg.extra_categories:
        if cfg.categories is None:
            raise ConfigError("extra_categories has no effect with `categories: null` (the category check is off)",
                              path, loaded.line("extra_categories"))
        cfg.categories = list(dict.fromkeys(cfg.categories + cfg.extra_categories))
    return cfg


_OVERRIDE_KEYS = {"timeouts", "skip", "solve_attempts", "allow"}
# build/deploy/solve are the stages; isolation (a second instance next to the
# first) and restart are optional parts of deploy that can be skipped alone.
_STAGES = {"build", "deploy", "isolation", "restart", "solve"}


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
            raise ConfigError(f"overrides.{pattern}.skip must be a list of {', '.join(sorted(_STAGES))}", path, line)
        for k, v in (settings.get("timeouts") or {}).items():
            if k not in ("build", "startup", "solve") or not isinstance(v, int) or v <= 0:
                raise ConfigError(f"overrides.{pattern}.timeouts.{k}: expected build/startup/solve with a positive integer",
                                  path, line)
        allow = settings.get("allow") or []
        if not isinstance(allow, list) or not all(isinstance(c, str) and c.startswith("E-") for c in allow):
            raise ConfigError(f"overrides.{pattern}.allow must be a list of error codes (E-...)", path, line)
        sa = settings.get("solve_attempts")
        if sa is not None and (not isinstance(sa, int) or sa < 1):
            raise ConfigError(f"overrides.{pattern}.solve_attempts must be a whole number ≥ 1", path, line)


def _check_required_tags(value: Any, path: Path, loaded) -> None:
    import re
    line = loaded.line("required_tags")
    if not isinstance(value, list):
        raise ConfigError("required_tags must be a list of {name, pattern, example?, prefix?}", path, line)
    for i, t in enumerate(value):
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not isinstance(t.get("pattern"), str):
            raise ConfigError(f"required_tags[{i}] needs a name and a pattern", path, loaded.line("required_tags", i))
        unknown = set(t) - {"name", "pattern", "example", "prefix"}
        if unknown:
            raise ConfigError(f"required_tags[{i}]: unknown key(s) {', '.join(sorted(unknown))}", path, loaded.line("required_tags", i))
        try:
            re.compile(t["pattern"])
        except re.error as exc:
            raise ConfigError(f"required_tags[{i}].pattern is not a valid regex: {exc}", path, loaded.line("required_tags", i)) from exc


def parse_size(text: Any) -> int | None:
    """Docker-style size ("512m", "1.5g", 1024) in bytes, or None."""
    import re
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([bkmgt]?)i?b?\s*", str(text).lower())
    if not m:
        return None
    return int(float(m.group(1)) * 1024 ** "bkmgt".index(m.group(2) or "b"))


def _check_budgets(value: Any, path: Path, loaded) -> None:
    line = loaded.line("budgets")
    if not isinstance(value, dict):
        raise ConfigError("budgets must be a mapping: memory, cpu, image_size, startup", path, line)
    for k, v in value.items():
        ok = {"memory": lambda x: parse_size(x) is not None, "image_size": lambda x: parse_size(x) is not None,
              "cpu": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0,
              "startup": lambda x: isinstance(x, int) and not isinstance(x, bool) and x > 0}.get(k)
        if ok is None:
            raise ConfigError(f"budgets.{k}: unknown budget (memory, cpu, image_size, startup)", path, loaded.line("budgets", k))
        if not ok(v):
            raise ConfigError(f"budgets.{k}: invalid value {v!r}", path, loaded.line("budgets", k))
