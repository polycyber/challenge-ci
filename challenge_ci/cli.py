"""challenge-ci command line.

  challenge-ci validate [PATH...]   static checks (no Docker)
  challenge-ci test PATH...         validate, build, deploy, check ports, run the solver
  challenge-ci plan                 (CI) pick the challenges a push/PR touches,
                                    validate them, and emit the job matrix
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from . import config as config_mod
from .discovery import Challenge, find_challenges, find_lookalikes, load_challenge, select
from .report import Reporter, diagnostics_table
from .validate import Validator, solver_path


def _repo_root(arg: str | None) -> Path:
    if arg:
        return Path(arg).resolve()
    p = Path.cwd().resolve()
    for cand in [p, *p.parents]:
        if (cand / ".git").exists() or any((cand / n).is_file() for n in config_mod.CONFIG_NAMES):
            return cand
    return p


def _load(args) -> tuple[Path, config_mod.Config, Reporter]:
    root = _repo_root(args.repo)
    reporter = Reporter.auto(root)
    try:
        cfg = config_mod.load(root, args.config)
    except config_mod.ConfigError as exc:
        reporter.error("E-CONFIG", str(exc), file=exc.path, line=exc.line,
                       hint="Fix .challenge-ci.yml (see docs/configuration.md of challenge-ci).")
        reporter.write_summary()
        sys.exit(2)
    reporter.allowed = lambda label: set(cfg.override_for(label).get("allow") or [])
    return root, cfg, reporter


def _resolve_paths(root: Path, cfg, paths: list[str], reporter: Reporter) -> list[Challenge]:
    out = []
    for p in paths:
        path = Path(p).resolve()
        if path.is_file() and path.name in ("challenge.yml", "challenge.yaml"):
            out.append(load_challenge(path, root))
            continue
        if path.is_dir():
            direct = [path / n for n in ("challenge.yml", "challenge.yaml") if (path / n).is_file()]
            if direct:
                out.append(load_challenge(direct[0], root))
                continue
            sub = [c for c in find_challenges(root, cfg) if _inside(c.dir, path)]
            if sub:
                out.extend(sub)
                continue
        reporter.error("E-NOT-A-CHALLENGE", f"{p}: no challenge.yml found there",
                       hint="Pass a challenge directory (the one holding challenge.yml), or the file itself.")
    return out


def _inside(p: Path, base: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _validate(root, cfg, reporter, selected: list[Challenge], everything: list[Challenge]) -> Validator:
    v = Validator(root, cfg, reporter)
    for ch in selected:
        v.check(ch)
    v.check_cross(everything, selected)
    return v


def _warn_orphans(reporter: Reporter, root: Path, paths: list[str]) -> None:
    for f in paths:
        reporter.warning("W-NO-CHALLENGE-YML", f"{f} changed, but neither its directory nor a parent holds a challenge.yml",
                         hint="Every challenge directory needs a challenge.yml (exact name, lowercase). If this file is not part "
                              "of a challenge, ignore this or add its path to `ignore` in .challenge-ci.yml.",
                         file=root / f)


def _changed_locally(root: Path, cfg, reporter: Reporter, everything: list[Challenge], base: str | None) -> list[Challenge] | None:
    """Challenges changed on this branch (same rule as CI, plus uncommitted work). None if undeterminable."""
    from .discovery import BaseNotFound, default_base, local_changed_files, select_files
    try:
        base = base or default_base(root)
        files = local_changed_files(root, base)
    except BaseNotFound as exc:
        reporter.error("E-NO-BASE", f"cannot tell what changed: {exc}",
                       hint="Add the main repository as a remote (git remote add upstream <url> && git fetch upstream), "
                            "pass --base <branch>, or name the challenge(s) to check.")
        return None
    except subprocess.CalledProcessError as exc:
        reporter.error("E-NO-BASE", f"cannot tell what changed: git failed ({(exc.stderr or '').strip()[:200]})",
                       hint="Run challenge-ci inside the git clone of the challenge repository, or name the challenge(s) to check.")
        return None
    sel = select_files(root, cfg, everything, files, since=f"since {base}")
    if cfg.path and any(f == cfg.path.relative_to(root).as_posix() for f in files):
        reporter.step(".challenge-ci.yml changed: CI will validate every challenge (`challenge-ci validate`)")
    reporter.step(sel.reason + (": " + ", ".join(c.rel for c in sel.challenges) if sel.challenges else ""))
    _warn_orphans(reporter, root, sel.orphan_paths)
    return sel.challenges


def cmd_validate(args) -> int:
    root, cfg, reporter = _load(args)
    everything = find_challenges(root, cfg)
    if args.paths:
        selected = _resolve_paths(root, cfg, args.paths, reporter)
    elif args.changed:
        selected = _changed_locally(root, cfg, reporter, everything, args.base)
        if selected is None:
            return _finish(reporter, [], root, "Validation")
    else:
        selected = everything
    reporter.step(f"validating {len(selected)} challenge(s) under {root}")
    _validate(root, cfg, reporter, selected, everything)
    return _finish(reporter, selected, root, "Validation")


def schedule_due(days: int | None, today: int | None = None) -> tuple[bool, int]:
    """(due, days until the next one) for a re-check every `days` days, counted from 1970-01-01."""
    import time as _time
    if not days:
        return False, 0
    today = int(_time.time() // 86400) if today is None else today
    left = (-today) % days
    return left == 0, left or days


def _write_outputs(matrix: list) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    payload = json.dumps({"include": matrix})
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"matrix={payload}\ncount={len(matrix)}\n")
    else:
        print(payload)


def cmd_plan(args) -> int:
    root, cfg, reporter = _load(args)
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        due, left = schedule_due(cfg.scheduled_rerun_days)
        if not due:
            why = ("scheduled re-checks are off (scheduled_rerun_days: 0)" if not cfg.scheduled_rerun_days else
                   f"not due today: every challenge is re-checked every {cfg.scheduled_rerun_days} day(s), next in {left} day(s)")
            reporter.step(why)
            reporter.summary(f"## Scheduled re-check skipped\n{why}.")
            _write_outputs([])
            reporter.write_summary()
            return 0
        reporter.step(f"scheduled re-check of every challenge (every {cfg.scheduled_rerun_days} day(s))")
    everything = find_challenges(root, cfg)
    only = [s for s in (args.only or "").replace("\n", ",").split(",") if s.strip()]
    if only == ["all"]:
        only = []
        event_name = "workflow_dispatch"
    else:
        event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    sel = select(root, cfg, everything, event_name=event_name, event_path=os.environ.get("GITHUB_EVENT_PATH"),
                 default_branch=args.default_branch, only=only or None)
    reporter.step(f"{sel.reason}")
    _warn_orphans(reporter, root, sel.orphan_paths)
    if sel.all_selected:
        for p in find_lookalikes(root, cfg):
            reporter.error("E-CHALLENGE-FILE-NAME", f"{p.name} looks like a challenge file but is not named challenge.yml",
                           hint="Rename it to challenge.yml; any other name is ignored by CTFd and Galvanize.", file=p)
    selected = sel.challenges
    _validate(root, cfg, reporter, selected, everything)
    if args.galvanize and cfg.deploy_engine == "galvanize":
        _galvanize_contract(root, cfg, reporter, [c for c in selected if c.data.get("type") == "zync" and not reporter.errors(c.label)])

    matrix = []
    for ch in selected:
        if reporter.errors(ch.label):
            continue
        instanced = ch.data.get("type") == "zync"
        solver = solver_path(ch)
        if not instanced and not solver:
            continue
        matrix.append({"path": ch.rel, "name": ch.name or ch.rel,
                       "stages": "build,deploy,isolation,restart,solve" if instanced else "solve"})
    _write_outputs(matrix)
    reporter.summary(f"### Runtime checks\n{len(matrix)} challenge(s) will be built/deployed/solved: "
                     + (", ".join(f"`{m['path']}`" for m in matrix) or "none"))
    return _finish(reporter, selected, root, "Validation", reason=sel.reason)


def _galvanize_contract(root: Path, cfg, reporter: Reporter, challenges: list[Challenge]) -> None:
    """Index the challenges with the real Galvanize: a challenge it would skip fails validation."""
    import shutil
    import tempfile

    from . import runtime
    from .galvanize_engine import GalvanizeEnv, GalvanizeEnvError
    if not challenges:
        return
    problem = runtime.docker_available()
    if problem:
        reporter.warning("W-GALVANIZE-UNCHECKED", f"Galvanize {cfg.galvanize_version} could not check the challenges: {problem}",
                         hint="Only challenge-ci's own checks ran. The runtime stage (with Docker) runs Galvanize again.")
        return
    reporter.step(f"indexing {len(challenges)} instanced challenge(s) with Galvanize {cfg.galvanize_version}")
    workdir = Path(tempfile.mkdtemp(prefix="ci-galvanize-"))
    env = GalvanizeEnv(cfg, workdir, runtime.run, runtime.run_net, step=reporter.step)
    try:
        env.start(challenges, root)
        _, skipped = env.reload()
    except GalvanizeEnvError as e:
        reporter.warning("W-GALVANIZE-UNCHECKED", f"Galvanize {cfg.galvanize_version} could not check the challenges: {e.message}",
                         hint="Only challenge-ci's own checks ran. The runtime stage runs Galvanize again.",
                         details=runtime.tail(e.details, 30))
        return
    finally:
        env.close()
        shutil.rmtree(workdir, ignore_errors=True)
    by_file = {c.file.relative_to(root).as_posix() if c.rel != "." else c.file.name: c for c in challenges}
    for path, reason in skipped:
        ch = by_file.get(path.lstrip("/"))
        reporter.error("E-GALVANIZE-SKIPPED", f"Galvanize {cfg.galvanize_version} refuses this challenge: {reason}",
                       hint="This is Galvanize's own parser, the one the event runs: the challenge would not exist for "
                            "players. Fix challenge.yml or the compose file as the reason says.",
                       file=ch.file if ch else root / path, challenge=ch.label if ch else "")
    if not skipped:
        reporter.ok(f"Galvanize {cfg.galvanize_version} accepts all {len(challenges)} instanced challenge(s)")


def cmd_test(args) -> int:
    from .runtime import ChallengeRun, docker_available

    root, cfg, reporter = _load(args)
    everything = find_challenges(root, cfg)
    if args.paths:
        selected = _resolve_paths(root, cfg, args.paths, reporter)
    else:
        # No path: check what this branch changed, as CI will on push/PR.
        selected = _changed_locally(root, cfg, reporter, everything, args.base)
        if selected is None:
            return _finish(reporter, [], root, "Test")
        if not selected:
            reporter.step("no challenge changed on this branch; name one to test it anyway: challenge-ci test <dir>")
    if not selected:
        return _finish(reporter, selected, root, "Test")
    if args.no_validate:
        # CI: the plan job already validated (and annotated) these challenges.
        for ch in selected:
            if ch.load_error:
                Validator(root, cfg, reporter).check(ch)
    else:
        _validate(root, cfg, reporter, selected, everything)
    stages = set(s.strip() for s in args.stages.split(",") if s.strip())
    problem = None
    rows = []
    footprints = []
    for ch in selected:
        if reporter.errors(ch.label):
            reporter.step(f"[{ch.label}] skipping build/deploy/solve: fix the validation errors first")
            rows.append((ch, {"validate": "failed"}))
            continue
        needs_docker = ch.data.get("type") == "zync" or solver_path(ch) is not None
        if not needs_docker:
            reporter.ok(f"[{ch.label}] static challenge without a solver: nothing to run")
            rows.append((ch, {"validate": "passed"}))
            continue
        if problem is None:
            problem = docker_available() or ""
        if problem:
            if not any(d.code == "E-DOCKER" for d in reporter.diagnostics):
                reporter.error("E-DOCKER", f"cannot run the runtime checks: {problem}",
                               hint="Start Docker (Docker Desktop/OrbStack/dockerd) and retry, or run `challenge-ci validate` for static checks only.")
            rows.append((ch, {"validate": "passed", "build": "not run (no Docker)"}))
            continue
        run = ChallengeRun(root, cfg, ch, reporter, keep=args.keep, stages=set(stages))
        run.execute()
        rows.append((ch, {"validate": "passed", **run.results}))
        if run.footprint:
            footprints.append((ch, run.footprint))
    table = ["| Challenge | Validate | Build | Deploy | Isolation | Restart | Solve |", "|---|---|---|---|---|---|---|"]
    for ch, res in rows:
        table.append(f"| `{ch.rel}` | " + " | ".join(_cell(res.get(k, "–")) for k in STAGE_COLUMNS) + " |")
    reporter.summary("### Challenge checks\n" + "\n".join(table))
    if footprints:
        reporter.summary(_footprint_markdown(footprints, cfg.expected_teams))
    if not reporter.github:
        _print_table(rows)
        if footprints:
            print("\n" + _footprint_markdown(footprints, cfg.expected_teams), file=sys.stderr)
    return _finish(reporter, selected, root, "Test")


STAGE_COLUMNS = ("validate", "build", "deploy", "isolation", "restart", "solve")


def _footprint_markdown(footprints, teams) -> str:
    from .runtime import human_size
    head = "| Challenge | Ready in | Idle RAM | Idle CPU | Images |" + (" Instances | Event RAM | Event CPU |" if teams else "")
    sep = "|---|---|---|---|---|" + ("---|---|---|" if teams else "")
    lines = [f"### Resource footprint (per instance, idle)" + (f", projected for {teams} teams" if teams else ""), "", head, sep]
    tot_mem = tot_cpu = 0.0
    for ch, f in footprints:
        row = (f"| `{ch.rel}` | {f['startup']:.0f}s | {human_size(f['memory'])} | {f['cpu']:.2f} | {human_size(f['image_size'])} |")
        if teams:
            n = f["instances"] or 1
            tot_mem += f["memory"] * n
            tot_cpu += f["cpu"] * n
            row += f" {n} | {human_size(f['memory'] * n)} | {f['cpu'] * n:.1f} |"
        lines.append(row)
    if teams and len(footprints) > 1:
        lines.append(f"| **total** | | | | | | **{human_size(tot_mem)}** | **{tot_cpu:.1f}** |")
    return "\n".join(lines)


def _print_table(rows) -> None:
    cols = STAGE_COLUMNS
    width = max([len("challenge")] + [len(ch.rel) for ch, _ in rows])
    mark = {"passed": "ok", "failed": "FAILED"}
    lines = ["", f"{'challenge':<{width}}  " + "  ".join(f"{c:<10}" for c in cols)]
    for ch, res in rows:
        cells = []
        for c in cols:
            v = res.get(c, "-")
            cells.append(f"{(mark.get(v) or v.split(' (')[0]):<10}")
        lines.append(f"{ch.rel:<{width}}  " + "  ".join(cells))
    print("\n".join(lines), file=sys.stderr)


HOOK_MARKER = "# installed by challenge-ci install-hook"


def cmd_install_hook(args) -> int:
    """Write a git hook that runs challenge-ci on the challenges this branch changes."""
    root = _repo_root(args.repo)
    try:
        hooks = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-path", "hooks"],
                               check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        print(f"error: {root} is not a git repository", file=sys.stderr)
        return 1
    hooks_dir = Path(hooks) if Path(hooks).is_absolute() else root / hooks
    name = "pre-push" if args.pre_push else "pre-commit"
    command = "challenge-ci test" if args.pre_push else "challenge-ci validate --changed"
    hook = hooks_dir / name
    if hook.exists() and HOOK_MARKER not in hook.read_text(errors="replace") and not args.force:
        print(f"error: {hook} already exists and was not written by challenge-ci; use --force to replace it, "
              f"or add `{command}` to it yourself", file=sys.stderr)
        return 1
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook.write_text(f"""#!/bin/sh
{HOOK_MARKER}
# Runs the same checks as CI on the challenges this branch changes.
# Skip once with: git {'push' if args.pre_push else 'commit'} --no-verify
if ! command -v challenge-ci >/dev/null 2>&1; then
    echo "challenge-ci is not installed (see its README); skipping the check" >&2
    exit 0
fi
exec {command}
""")
    hook.chmod(0o755)
    print(f"installed {hook}: runs `{command}` before every {'push' if args.pre_push else 'commit'}")
    return 0


def _cell(v: str) -> str:
    return {"passed": "✅ passed", "failed": "❌ failed"}.get(v, v)


def _finish(reporter: Reporter, selected, root: Path, title: str, reason: str = "") -> int:
    errors = [d for d in reporter.diagnostics if d.level == "error"]
    warnings = [d for d in reporter.diagnostics if d.level == "warning"]
    head = f"## {title}: " + ("❌ failed" if errors else "✅ passed")
    lines = [head, ""]
    if reason:
        lines.append(f"_{reason}_\n")
    lines.append(f"{len(selected)} challenge(s) checked, {len(errors)} error(s), {len(warnings)} warning(s).\n")
    table = diagnostics_table(reporter.diagnostics, root)
    if table:
        lines.append(table)
    reporter._summary.insert(0, "\n".join(lines))
    reporter.flush_annotations()
    reporter.write_summary()
    report = os.environ.get("CHALLENGE_CI_REPORT") or getattr(_finish, "report", None)
    if report:
        Path(report).write_text(json.dumps([
            {"level": d.level, "code": d.code, "challenge": d.challenge, "message": d.message, "hint": d.hint,
             "file": str(d.file) if d.file else None, "line": d.line} for d in reporter.diagnostics], indent=2))
    msg = f"{title}: {len(errors)} error(s), {len(warnings)} warning(s) in {len(selected)} challenge(s)"
    reporter.step(msg)
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="challenge-ci", description="Check CTF challenges (challenge.yml, Docker image, ports, solver).")
    parser.add_argument("--version", action="version", version=f"challenge-ci {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--repo", help="repository root (default: the enclosing git repository)")
        p.add_argument("--config", help="config file relative to the repo root (default: .challenge-ci.yml)")
        p.add_argument("--report", help="also write every diagnostic as JSON to this file")

    p = sub.add_parser("validate", help="static checks only, no Docker")
    common(p)
    p.add_argument("paths", nargs="*", help="challenge directories (default: every challenge)")
    p.add_argument("--changed", action="store_true", help="only the challenges changed on this branch (incl. uncommitted files)")
    p.add_argument("--base", help="branch to compare with for --changed (default: upstream/main, else origin/main)")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("test", help="validate, build, deploy, check ports and run the solver")
    common(p)
    p.add_argument("paths", nargs="*",
                   help="challenge directories (default: the challenges changed on this branch, incl. uncommitted files)")
    p.add_argument("--base", help="branch to compare with when no path is given (default: upstream/main, else origin/main)")
    p.add_argument("--stages", default="build,deploy,isolation,restart,solve",
                   help="comma-separated subset of build,deploy,isolation,restart,solve")
    p.add_argument("--keep", action="store_true", help="leave the deployment running afterwards (for debugging)")
    p.add_argument("--no-validate", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("plan", help="(CI) select challenges from the GitHub event, validate them, output the job matrix")
    common(p)
    p.add_argument("--only", help="comma-separated challenge paths or names, or 'all'")
    p.add_argument("--default-branch", default=os.environ.get("DEFAULT_BRANCH", "main"))
    p.add_argument("--galvanize", action="store_true", help="also index the challenges with the real Galvanize (needs Docker)")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("install-hook", help="install a git hook running the checks before each commit (or push)")
    p.add_argument("--repo", help="repository root (default: the enclosing git repository)")
    p.add_argument("--pre-push", action="store_true", help="full test (Docker) before each push instead of validate before each commit")
    p.add_argument("--force", action="store_true", help="replace an existing hook not written by challenge-ci")
    p.set_defaults(func=cmd_install_hook)

    args = parser.parse_args(argv)
    _finish.report = getattr(args, "report", None)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
