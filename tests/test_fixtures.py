"""End-to-end: run the CLI on the fixture repositories and compare diagnostics."""

import json
from pathlib import Path

import pytest
import yaml

from challenge_ci.cli import main

FIXTURES = Path(__file__).parent / "fixtures"
GOOD = FIXTURES / "repo"
BROKEN = FIXTURES / "broken"
EXPECTED = yaml.safe_load((BROKEN / "expected.yml").read_text())


def run_cli(tmp_path, *args):
    report = tmp_path / "report.json"
    code = main([*args, "--report", str(report)])
    return code, json.loads(report.read_text())


def _check_expected(path, codes):
    want = {c for c in EXPECTED[path] if not c.startswith("!")}
    banned = {c[1:] for c in EXPECTED[path] if c.startswith("!")}
    assert want <= codes, f"expected {want - codes}, got {codes}"
    assert not banned & codes, f"must not report {banned & codes}"


def test_good_repo_validates(tmp_path):
    code, diags = run_cli(tmp_path, "validate", "--repo", str(GOOD))
    assert code == 0, diags
    assert diags == []


@pytest.mark.parametrize("path", [p for p in EXPECTED if p.startswith("static/")])
def test_static_broken(tmp_path, path):
    code, diags = run_cli(tmp_path, "validate", "--repo", str(BROKEN), str(BROKEN / path))
    codes = {d["code"] for d in diags}
    assert code == (1 if any(c.startswith("E-") for c in EXPECTED[path]) else 0)
    _check_expected(path, codes)
    assert all(d["hint"] for d in diags if d["level"] == "error"), "every error needs a hint"


@pytest.mark.docker
@pytest.mark.parametrize("path", sorted(p.relative_to(GOOD).as_posix() for p in GOOD.glob("*/*") if p.is_dir()))
def test_good_challenges_pass(tmp_path, path):
    code, diags = run_cli(tmp_path, "test", "--repo", str(GOOD), str(GOOD / path))
    assert code == 0, [d for d in diags if d["level"] == "error"]


@pytest.mark.docker
@pytest.mark.parametrize("path", [p for p in EXPECTED if p.startswith("runtime/")])
def test_runtime_broken(tmp_path, path):
    code, diags = run_cli(tmp_path, "test", "--repo", str(BROKEN), str(BROKEN / path))
    codes = {d["code"] for d in diags}
    assert code == 1
    _check_expected(path, codes)


def _git(repo, *args):
    import subprocess
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def test_local_changed_selection(tmp_path):
    """`challenge-ci validate --changed`: commits, staged, unstaged, untracked and deleted files, like CI."""
    import shutil

    repo = tmp_path / "fork"
    shutil.copytree(GOOD, repo)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/upstream/main", "HEAD")   # as after `git fetch upstream`
    _git(repo, "checkout", "-qb", "add-my-chall")

    (repo / "web/http-ok/README.md").write_text("committed change\n")
    _git(repo, "commit", "-qam", "edit")
    (repo / "pwn/tcp-ok/README.md").write_text("staged change\n")
    _git(repo, "add", "pwn/tcp-ok/README.md")
    (repo / "web/compose-ok/README.md").write_text("unstaged change\n")
    (repo / "crypto/offline-ok/handout/cipher.txt").unlink()            # deleted, still listed in files:
    new = repo / "misc/new-chall"
    new.mkdir(parents=True)
    (new / "challenge.yml").write_text("name: New\nauthor: me\ncategory: misc\ndescription: x\nvalue: 1\ntype: standard\nflags:\n  - ctf{new}\n")
    orphan = repo / "misc/forgot-yml"
    orphan.mkdir()
    (orphan / "Dockerfile").write_text("FROM scratch\n")

    code, diags = run_cli(tmp_path, "validate", "--repo", str(repo), "--changed")
    codes = {(d["challenge"], d["code"]) for d in diags}
    assert ("crypto/offline-ok", "E-FILE-MISSING") in codes        # the deletion is checked
    assert ("misc/new-chall", "E-REQUIRED-FILE") in codes           # untracked challenge is checked (no README)
    assert any(c == "W-NO-CHALLENGE-YML" for _, c in codes)         # directory without challenge.yml
    assert code == 1


def test_local_changed_needs_a_base(tmp_path):
    import shutil

    repo = tmp_path / "lonely"
    shutil.copytree(GOOD, repo)
    _git(repo, "init", "-q", "-b", "main")
    code, diags = run_cli(tmp_path, "test", "--repo", str(repo))
    assert code == 1 and [d["code"] for d in diags] == ["E-NO-BASE"]
