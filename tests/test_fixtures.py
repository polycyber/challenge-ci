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


def test_good_repo_validates(tmp_path):
    code, diags = run_cli(tmp_path, "validate", "--repo", str(GOOD))
    assert code == 0, diags
    assert diags == []


@pytest.mark.parametrize("path", [p for p in EXPECTED if p.startswith("static/")])
def test_static_broken(tmp_path, path):
    code, diags = run_cli(tmp_path, "validate", "--repo", str(BROKEN), str(BROKEN / path))
    codes = {d["code"] for d in diags}
    assert code == 1
    missing = set(EXPECTED[path]) - codes
    assert not missing, f"expected {missing}, got {codes}"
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
    assert set(EXPECTED[path]) <= codes, f"expected {EXPECTED[path]}, got {codes}"
