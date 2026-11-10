"""Finding challenges, and working out which ones a change touches.

A challenge is any directory holding a challenge.yml (or challenge.yaml),
at any depth under the configured root, like Galvanize's own index. Nothing
assumes a category/challenge layout.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import yamlloc
from .config import Config

CHALLENGE_FILES = ("challenge.yml", "challenge.yaml")
# Names an author may have used by mistake; reported instead of ignored.
LOOKALIKE_FILES = {"Challenge.yml", "Challenge.yaml", "challenge.yml.txt", "challenges.yml",
                   "challenge.YML", "chall.yml", "challenge.json", "challenge.toml"}


@dataclass
class Challenge:
    dir: Path
    file: Path
    rel: str                       # directory relative to the repository root
    loaded: yamlloc.LoadedYaml | None = None
    load_error: yamlloc.YamlError | None = None

    @property
    def data(self) -> dict[str, Any]:
        d = self.loaded.data if self.loaded else None
        return d if isinstance(d, dict) else {}

    @property
    def name(self) -> str:
        n = self.data.get("name")
        return n if isinstance(n, str) else ""

    @property
    def category(self) -> str:
        c = self.data.get("category")
        return c if isinstance(c, str) else ""

    @property
    def label(self) -> str:
        return self.rel

    def line(self, *path: Any) -> int | None:
        return self.loaded.line(*path) if self.loaded else None


def find_challenges(repo_root: Path, cfg: Config) -> list[Challenge]:
    base = (repo_root / cfg.challenges_root).resolve()
    out: list[Challenge] = []
    for dirpath, dirnames, filenames in os.walk(base):
        d = Path(dirpath)
        rel = _rel(d, repo_root)
        if rel != "." and cfg.is_ignored(rel):
            dirnames[:] = []
            continue
        dirnames.sort()
        for name in CHALLENGE_FILES:
            if name in filenames:
                out.append(load_challenge(d / name, repo_root))
                # Like Galvanize: a challenge directory is not searched further.
                dirnames[:] = []
                break
    return out


def load_challenge(file: Path, repo_root: Path) -> Challenge:
    ch = Challenge(dir=file.parent, file=file, rel=_rel(file.parent, repo_root))
    try:
        ch.loaded = yamlloc.load(file)
    except yamlloc.YamlError as exc:
        ch.load_error = exc
    return ch


def find_lookalikes(repo_root: Path, cfg: Config) -> list[Path]:
    base = (repo_root / cfg.challenges_root).resolve()
    hits = []
    for dirpath, dirnames, filenames in os.walk(base):
        d = Path(dirpath)
        rel = _rel(d, repo_root)
        if rel != "." and cfg.is_ignored(rel):
            dirnames[:] = []
            continue
        if any(n in filenames for n in CHALLENGE_FILES):
            continue
        for n in filenames:
            if n in LOOKALIKE_FILES:
                hits.append(d / n)
    return hits


def _rel(path: Path, root: Path) -> str:
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return str(path)
    return rel.as_posix() or "."


# ── change detection ─────────────────────────────────────────────────────────

@dataclass
class Selection:
    challenges: list[Challenge]
    reason: str
    orphan_paths: list[str] = field(default_factory=list)  # changed files under no challenge
    all_selected: bool = False


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def changed_files(repo_root: Path, event_name: str, event: dict[str, Any], default_branch: str | None) -> list[str] | None:
    """Files changed by this push/PR, or None when 'everything' should be checked."""
    zero = "0" * 40
    base = head = None
    if event_name in ("pull_request", "pull_request_target"):
        base = event.get("pull_request", {}).get("base", {}).get("sha")
        head = "HEAD"
    elif event_name == "push":
        before, after = event.get("before"), event.get("after") or "HEAD"
        head = after
        if before and before != zero:
            base = before
        elif default_branch:
            # New branch (typical in a fork): compare with where it left the default branch.
            try:
                base = _git(repo_root, "merge-base", f"origin/{default_branch}", head).strip()
            except subprocess.CalledProcessError:
                base = None
            if base == _git(repo_root, "rev-parse", head).strip():
                # Pushing the default branch itself as a new ref: nothing to compare with.
                return None
    if not base:
        return None
    try:
        # --relative: paths relative to repo_root (which may be a subdirectory of the checkout)
        out = _git(repo_root, "diff", "--name-only", "--relative", "--no-renames", base, head)
    except subprocess.CalledProcessError:
        return None
    return [line for line in out.splitlines() if line.strip()]


def select(repo_root: Path, cfg: Config, all_challenges: list[Challenge], *,
           event_name: str = "", event_path: str | None = None, default_branch: str | None = None,
           only: list[str] | None = None) -> Selection:
    if only:
        wanted = []
        for c in all_challenges:
            if any(c.rel == o.strip("/") or c.rel.startswith(o.strip("/") + "/") or c.name == o for o in only):
                wanted.append(c)
        return Selection(wanted, f"selected by filter: {', '.join(only)}")

    event: dict[str, Any] = {}
    if event_path and Path(event_path).is_file():
        event = json.loads(Path(event_path).read_text())

    if event_name in ("workflow_dispatch", "schedule", "") or not event:
        return Selection(all_challenges, f"event '{event_name or 'local'}' checks every challenge", all_selected=True)

    files = changed_files(repo_root, event_name, event, default_branch)
    if files is None:
        return Selection(all_challenges, "could not determine the changed files, checking every challenge", all_selected=True)
    return select_files(repo_root, cfg, all_challenges, files)


def select_files(repo_root: Path, cfg: Config, all_challenges: list[Challenge], files: list[str],
                 since: str = "") -> Selection:
    """The challenges owning the given changed files (paths relative to repo_root)."""
    by_dir = {c.rel: c for c in all_challenges}
    picked: dict[str, Challenge] = {}
    orphans: list[str] = []
    config_changed = False
    for f in files:
        if cfg.path and f == _rel(cfg.path, repo_root):
            config_changed = True
            continue
        parts = Path(f).parts
        owner = None
        for i in range(len(parts) - 1, 0, -1):
            cand = Path(*parts[:i]).as_posix()
            if cand in by_dir:
                owner = by_dir[cand]
                break
        if owner is None and "." in by_dir and len(parts) >= 1:
            owner = by_dir["."]
        if owner:
            picked[owner.rel] = owner
        elif not (repo_root / f).exists():
            continue  # deleted together with its challenge
        elif not cfg.is_ignored(f) and len(parts) >= 3 and _under_root(f, cfg):
            # Something like category/new-chall/Dockerfile with no challenge.yml next to it.
            orphans.append(f)

    if config_changed:
        return Selection(all_challenges, "the CI config file changed, checking every challenge", orphans, all_selected=True)
    chosen = [by_dir[k] for k in sorted(picked)]
    reason = f"{len(files)} changed file(s){' ' + since if since else ''} touch {len(chosen)} challenge(s)"
    return Selection(chosen, reason, orphans)


# ── local change detection (authors, before pushing) ─────────────────────────

class BaseNotFound(Exception):
    pass


def default_base(repo_root: Path) -> str:
    """upstream/<default> when the CONTRIBUTING setup is used (fork + upstream remote), else origin/<default>."""
    for remote in ("upstream", "origin"):
        try:
            head = _git(repo_root, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD").strip()
            return head
        except subprocess.CalledProcessError:
            pass
        for branch in ("main", "master"):
            try:
                _git(repo_root, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}")
                return f"{remote}/{branch}"
            except subprocess.CalledProcessError:
                continue
    raise BaseNotFound("no upstream/main or origin/main to compare with")


def local_changed_files(repo_root: Path, base: str) -> list[str]:
    """Files changed since the branch left `base`: commits, staged and unstaged edits, untracked files."""
    try:
        merge_base = _git(repo_root, "merge-base", base, "HEAD").strip()
    except subprocess.CalledProcessError as exc:
        raise BaseNotFound(f"'{base}' is not a known branch or commit") from exc
    files: list[str] = []
    for args in (("diff", "--name-only", "--relative", "--no-renames", merge_base),
                 ("ls-files", "--others", "--exclude-standard")):
        files += [line for line in _git(repo_root, *args).splitlines() if line.strip()]
    return list(dict.fromkeys(files))


def _under_root(path: str, cfg: Config) -> bool:
    root = cfg.challenges_root.strip("./")
    return not root or path.startswith(root + "/")
