import pytest

from challenge_ci import galvanize as gz
from challenge_ci import yamlloc
from challenge_ci.flags import FlagMatcher
from challenge_ci.runtime import parse_proc_net


def test_yaml_lines_and_duplicates():
    y = yamlloc.loads("name: a\nflags:\n  - x\n  - y\nname: b\n")
    assert y.line("flags", 1) == 4
    assert y.duplicates == [(("name",), 1, 5)]


@pytest.mark.parametrize("text,needle", [
    ("author: !ntr'x\n", "YAML tag"),
    ("flags: [ctf{x}]\n", "block list"),
    ("description: a: b\n", "': '"),
    ("name: a\n\tvalue: 1\n", "TAB"),
])
def test_yaml_error_hints(text, needle):
    with pytest.raises(yamlloc.YamlError) as exc:
        yamlloc.loads(text)
    assert needle in exc.value.hint or needle in exc.value.message


@pytest.mark.parametrize("raw,cport,proto,hint,host", [
    (1337, 1337, "tcp", "", None),
    ("53/udp", 53, "udp", "", None),
    ("22/ssh", 22, "tcp", "ssh", None),
    ("8080:80", 80, "tcp", "", 8080),
    ("2222:22/ssh", 22, "tcp", "ssh", 2222),
])
def test_parse_port(raw, cport, proto, hint, host):
    p = gz.parse_port(raw)
    assert (p.container_port, p.protocol, p.hint, p.host_port) == (cport, proto, hint, host)


@pytest.mark.parametrize("raw", [0, 70000, "abc", "", True, 1.5, "a:b:c:d"])
def test_parse_port_rejects(raw):
    with pytest.raises(ValueError):
        gz.parse_port(raw)


def test_proc_net_parsing():
    text = """## tcp
  sl  local_address rem_address   st
   0: 0100007F:0539 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1 1
   1: 00000000:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1 1
   2: 0100007F:1F91 0100007F:9999 01 00000000:00000000 00:00000000 00000000     0        0 1 1
## tcp6
   0: 00000000000000000000000000000000:0050 00000000000000000000000000000000:0000 0A 0 0 0 0
## udp
   0: 00000000:0035 00000000:0000 07 0 0 0 0
"""
    assert parse_proc_net(text) == [("127.0.0.1", 1337, "tcp"), ("0.0.0.0", 8080, "tcp"), ("::", 80, "tcp"), ("0.0.0.0", 53, "udp")]


def test_flag_matcher():
    m = FlagMatcher.from_challenge({"flags": ["ctf{a}", {"type": "regex", "content": r"ctf\{b\d+\}"},
                                             {"content": "ctf{CaSe}", "data": "case_insensitive"}]})
    assert m.check("blah\nctf{a}\n").ok
    assert m.check("the flag is ctf{a}!").ok
    assert m.check("ctf{b42}").ok
    assert m.check("CTF{case}").ok
    v = m.check("ctf{A}")
    assert not v.ok and "case" in v.message
    assert "nothing" in m.check("").message
    assert "no flag" in m.check("done").message
    v = m.check("flag{a}")
    assert not v.ok and "only the prefix differs" in v.message and "flag{...}" in v.message


def test_compose_inline_mapping_rejected(tmp_path):
    with pytest.raises(gz.GalvanizeError) as exc:
        gz.resolve_compose(tmp_path, {"compose_definition": {"services": {"a": {"image": "x"}}}})
    assert exc.value.code == "E-COMPOSE-INLINE-TYPE"


def test_tcp_deployment_render():
    dep = gz.build_deployment({"playbook_name": "tcp", "deploy_parameters": {
        "image": "img", "published_ports": [1337, "22/ssh", "53/udp"], "env": {"A": 1}}},
        None, project="p", limits={"memory": "256m", "pids_limit": 100})
    svc = dep.compose["services"]["tcp"]
    assert svc["ports"] == ["1337", "22", "53/udp"]
    assert svc["environment"] == {"A": "1"}
    assert svc["deploy"]["resources"]["limits"] == {"memory": "256m", "pids": 100}
    assert [(e.port, e.protocol, e.scheme) for e in dep.endpoints] == [(1337, "tcp", ""), (22, "tcp", "ssh"), (53, "udp", "")]
    assert dep.endpoints[1].connection_info("h") == "ssh://h:22"


def test_every_code_is_documented():
    import re
    from pathlib import Path

    root = Path(__file__).parent.parent
    used = set()
    for f in (root / "challenge_ci").glob("*.py"):
        used |= set(re.findall(r'"([EWN]-[A-Z0-9-]+)"', f.read_text()))
    doc = (root / "docs" / "errors.md").read_text()
    anchors = {m.lower() for m in re.findall(r"^### ([EWN]-[A-Z0-9-]+)$", doc, re.M)}
    anchors |= set(re.findall(r'<a id="([ewn]-[a-z0-9-]+)"></a>', doc))
    missing = sorted(c for c in used if c.lower() not in anchors)
    assert not missing, f"undocumented codes: {missing}"


DIGEST = "sha256:" + "a" * 64


@pytest.mark.parametrize("ref", [
    "nssha-1", "my_chall", "my__chall", "my--chall", "a.b", "ghcr.io/polycyber/up:latest",
    "localhost/chall", "localhost:5000/chall:v1", "chall:V1.0", "chall:_x", f"chall@{DIGEST}",
    f"chall:v1@{DIGEST}", "Registry.Example.com/x", "PolyCyber/up", "[::1]:5000/chall",
    "rabb-it-h-o-l_web:latest", "a/b/c/d", "chall:" + "x" * 128,
])
def test_image_reference_valid(ref):
    from challenge_ci import dockerref
    assert dockerref.problem(ref) is None


@pytest.mark.parametrize("ref,why", [
    ("Mistakes", "capital"), ("UP", "capital"), ("ghcr.io/PolyCyber/up", "capital"), ("my-Image", "capital"),
    ("chall:", "tag after ':' is empty"), ("chall:a:b", "':'"), ("chall:" + "x" * 129, "129 characters"),
    ("chall:-v1", "cannot start"), ("a//b", "malformed"), ("chall-", "malformed"), ("-chall", "malformed"),
    ("a___b", "malformed"), ("chall name", "spaces"), (" chall", "spaces"), ("", "empty"),
    ("chall@sha256:abc", "digest"), ("bad_host!/x", "'!'"), ("ghcr.io/", "empty"), ("a/" * 128 + "b", "255"),
])
def test_image_reference_invalid(ref, why):
    from challenge_ci import dockerref
    problem = dockerref.problem(ref)
    assert problem and why in problem, problem


def _validate_category(tmp_path, category, config=None):
    from challenge_ci import config as config_mod
    from challenge_ci.discovery import load_challenge
    from challenge_ci.report import Reporter
    from challenge_ci.validate import Validator

    if config is not None:
        (tmp_path / ".challenge-ci.yml").write_text(config)
    d = tmp_path / "chall"
    d.mkdir()
    (d / "challenge.yml").write_text(f"name: x\nauthor: x\ncategory: {category}\ndescription: x\nvalue: 1\n"
                                     "type: standard\nflags:\n  - f{{x}}\n")
    r = Reporter(root=tmp_path)
    Validator(tmp_path, config_mod.load(tmp_path), r).check(load_challenge(d / "challenge.yml", tmp_path))
    return [x for x in r.diagnostics if x.code == "E-CATEGORY"]


@pytest.mark.parametrize("category", ["Stegano", "Video Games", "OSINT", "Pwn", "AI"])
def test_default_categories_accept(tmp_path, category):
    assert _validate_category(tmp_path, category) == []


@pytest.mark.parametrize("category", ["steg", "Steg", "Steganography", "Stéganographie", "pwn", "crypto", "Forensics", "Propolys"])
def test_default_categories_reject_with_full_list(tmp_path, category):
    from challenge_ci.config import DEFAULT_CATEGORIES
    (diag,) = _validate_category(tmp_path, category)
    assert all(c in diag.hint for c in DEFAULT_CATEGORIES)


def test_categories_overridable(tmp_path):
    assert _validate_category(tmp_path, "steg", "categories: [steg, web]\n") == []


def test_categories_check_can_be_disabled(tmp_path):
    assert _validate_category(tmp_path, "Anything", "categories: null\n") == []


def test_extra_categories_extend_the_default(tmp_path):
    assert _validate_category(tmp_path, "Propolys", "extra_categories: [Propolys]\n") == []
    (tmp_path / "b").mkdir()
    assert _validate_category(tmp_path / "b", "Stegano", "extra_categories: [Propolys]\n") == []


def test_extra_categories_extend_a_custom_list(tmp_path):
    cfg = "categories: [steg]\nextra_categories: [Propolys]\n"
    assert _validate_category(tmp_path, "Propolys", cfg) == []
    (tmp_path / "b").mkdir()
    assert len(_validate_category(tmp_path / "b", "Stegano", cfg)) == 1   # default list replaced


@pytest.mark.parametrize("text,needle", [
    ("categories: null\nextra_categories: [X]\n", "no effect"),
    ("overrides:\n  a/b:\n    timeout: {solve: 5}\n", "unknown setting"),
    ("overrides:\n  a/b:\n    skip: [deploy, test]\n", "skip must be"),
    ("overrides:\n  a/b:\n    timeouts: {solve: -1}\n", "positive integer"),
    ("overrides:\n  a/b:\n    solve_attempts: 0\n", "solve_attempts"),
    ("overrides:\n  a/b: skip\n", "mapping"),
])
def test_config_rejects_bad_customisation(tmp_path, text, needle):
    from challenge_ci import config as config_mod
    (tmp_path / ".challenge-ci.yml").write_text(text)
    with pytest.raises(config_mod.ConfigError) as exc:
        config_mod.load(tmp_path)
    assert needle in str(exc.value) and exc.value.line


def test_documented_settings_exist():
    """Every key in the configuration table is a real setting, and every setting is documented."""
    import re
    from dataclasses import fields
    from pathlib import Path
    from challenge_ci.config import Config

    doc = (Path(__file__).parent.parent / "docs" / "configuration.md").read_text()
    table = doc.split("## Settings", 1)[1].split("###", 1)[0]
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", table, re.M))
    real = {f.name for f in fields(Config)} - {"path"}
    assert documented == real, f"undocumented: {real - documented}, unknown: {documented - real}"


def _validate(tmp_path, yml, config=None, files=None):
    from challenge_ci import config as config_mod
    from challenge_ci.discovery import load_challenge
    from challenge_ci.report import Reporter
    from challenge_ci.validate import Validator

    if config is not None:
        (tmp_path / ".challenge-ci.yml").write_text(config)
    d = tmp_path / "chall"
    d.mkdir(exist_ok=True)
    (d / "challenge.yml").write_text(yml)
    for name, content in (files or {}).items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(content)
    cfg = config_mod.load(tmp_path)
    r = Reporter(root=tmp_path)
    r.allowed = lambda label: set(cfg.override_for(label).get("allow") or [])
    Validator(tmp_path, cfg, r).check(load_challenge(d / "challenge.yml", tmp_path))
    return r.diagnostics


BASE = "name: x\nauthor: x\ncategory: Misc\ndescription: x\nvalue: 100\ntype: standard\nflags:\n  - f{{x}}\n"


@pytest.mark.parametrize("tags,code", [
    (None, "E-TAG-REQUIRED"),
    (["A:me"], "E-TAG-REQUIRED"),
    (["CFSS:0.3/TS:I/E:M"], "E-TAG-MALFORMED"),
    (["cfss 0.3"], "E-TAG-MALFORMED"),
    (["CFSS:0.3/TS:I/E:M/HSFC:N=4-7"], None),
    (["A:me", "CFSS:2.5/TS:B/E:E/HSFC:Y=0-0"], None),
])
def test_cfss_tag_required_by_default(tmp_path, tags, code):
    yml = BASE + ("tags:\n" + "".join(f"  - \"{t}\"\n" for t in tags) if tags else "")
    codes = {d.code for d in _validate(tmp_path, yml)} & {"E-TAG-REQUIRED", "E-TAG-MALFORMED"}
    assert codes == ({code} if code else set())


def test_allow_turns_an_error_into_a_warning(tmp_path):
    cfg = "required_tags: null\noverrides:\n  chall:\n    allow: [E-PLACEHOLDER]\n"
    diags = _validate(tmp_path, BASE.replace("name: x", "name: Nom du défi"), cfg)
    (d,) = [d for d in diags if d.code == "E-PLACEHOLDER"]
    assert d.level == "warning" and "accepted" in d.message


def test_fake_flag_in_handout_is_not_a_mismatch(tmp_path):
    yml = ("name: x\nauthor: x\ncategory: Web\ndescription: x\nvalue: 1\ntype: zync\nplaybook_name: http\n"
           "deploy_parameters:\n  image: x\nflags:\n  - f{real}\n")
    files = {"Dockerfile": "FROM python:3.12\nCOPY app/ /app/\n", "app/flag.txt": "f{real}\n",
             "public/flag.txt": "f{fake_for_local_testing}\n"}
    assert not [d for d in _validate(tmp_path, yml, "required_tags: null\n", files) if d.code == "E-FLAG-MISMATCH"]


def test_env_overrides_dockerfile_flag(tmp_path):
    yml = ("name: x\nauthor: x\ncategory: Web\ndescription: x\nvalue: 1\ntype: zync\nplaybook_name: http\n"
           "deploy_parameters:\n  image: x\n  env:\n    FLAG: f{real}\nflags:\n  - f{real}\n")
    files = {"Dockerfile": "FROM python:3.12\nENV FLAG=f{placeholder_overridden_at_deploy}\n"}
    assert not [d for d in _validate(tmp_path, yml, "required_tags: null\n", files) if d.code == "E-FLAG-MISMATCH"]


def test_footprint_size_parsing():
    from challenge_ci.runtime import human_size, parse_docker_size
    assert parse_docker_size("12.5MiB") == int(12.5 * 1024 ** 2)
    assert parse_docker_size("1.2GB") == int(1.2 * 1000 ** 3)
    assert parse_docker_size("0B") == 0
    assert human_size(3 * 1024 ** 3) == "3.0 GiB"


@pytest.mark.parametrize("out", ["s3cr3t_v4lue", "the answer is s3cr3t_v4lue\n"])
def test_bare_value_is_named(out):
    m = FlagMatcher.from_challenge({"flags": ["polycyber{s3cr3t_v4lue}"]})
    v = m.check(out)
    assert not v.ok and "between the flag's braces" in v.message and 'polycyber{{{value}}}' in v.hint


def test_wrapped_value_passes():
    assert FlagMatcher.from_challenge({"flags": ["polycyber{s3cr3t_v4lue}"]}).check("polycyber{s3cr3t_v4lue}").ok


@pytest.mark.parametrize("fmt,example", [
    (None, "flag{...}"), (r"^polycyber\{.+\}$", "polycyber{...}"), (r"^CTF\{[a-z0-9_]+\}$", "CTF{...}"),
    (r"^(flag|FLAG)\{.+\}$", "flag{...}"), (r"^24hCTF\{.+\}", "24hCTF{...}"),
])
def test_example_flag_follows_flag_format(fmt, example):
    from challenge_ci.config import Config
    assert Config(flag_format=fmt).example_flag() == example


def test_hints_use_the_repository_flag_format(tmp_path):
    yml = "name: x\nauthor: x\ncategory: Misc\ndescription: x\nvalue: 1\ntype: standard\n"
    (d,) = [d for d in _validate(tmp_path, yml, "flag_format: '^24hCTF\\{.+\\}$'\nrequired_tags: null\n") if d.code == "E-NO-FLAG"]
    assert "24hCTF{...}" in d.hint and "polycyber" not in d.hint


def _gh_reporter(tmp_path, monkeypatch, n_files, per_file):
    from challenge_ci.report import Reporter
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    r = Reporter.auto(tmp_path)
    for i in range(n_files):
        for j in range(per_file):
            r.error("E-TYPE", f"problem {j}", file=tmp_path / f"c{i}" / "challenge.yml", line=j + 1, challenge=f"c{i}")
    return r


def test_annotations_individual_under_the_limit(tmp_path, monkeypatch, capsys):
    r = _gh_reporter(tmp_path, monkeypatch, 3, 2)
    capsys.readouterr()
    r.flush_annotations()
    out = [l for l in capsys.readouterr().out.splitlines() if l.startswith("::error")]
    assert len(out) == 6


def test_annotations_grouped_over_the_limit(tmp_path, monkeypatch, capsys):
    r = _gh_reporter(tmp_path, monkeypatch, 4, 5)       # 20 errors in 4 files -> 4 grouped annotations
    capsys.readouterr()
    r.flush_annotations()
    out = [l for l in capsys.readouterr().out.splitlines() if l.startswith("::error")]
    assert len(out) == 4 and all("5 error(s)" in l for l in out)


def test_annotations_overflow_note(tmp_path, monkeypatch, capsys):
    r = _gh_reporter(tmp_path, monkeypatch, 25, 1)       # 25 files -> 9 + 1 overflow note
    capsys.readouterr()
    r.flush_annotations()
    out = [l for l in capsys.readouterr().out.splitlines() if l.startswith("::error")]
    assert len(out) == 10 and "16 more error(s)" in out[-1]


def test_network_errors_are_retried(monkeypatch):
    from challenge_ci import runtime
    calls = []
    outputs = iter([runtime.RunResult(1, "Error: toomanyrequests: rate limit"), runtime.RunResult(0, "ok")])
    monkeypatch.setattr(runtime, "run", lambda cmd, **kw: calls.append(cmd) or next(outputs))
    monkeypatch.setattr(runtime.time, "sleep", lambda s: None)
    notes = []
    assert runtime.run_net(["docker", "pull", "x"], on_retry=notes.append).returncode == 0
    assert len(calls) == 2 and "toomanyrequests" in notes[0]


def test_challenge_errors_are_not_retried(monkeypatch):
    from challenge_ci import runtime
    calls = []
    monkeypatch.setattr(runtime, "run", lambda cmd, **kw: calls.append(cmd) or runtime.RunResult(1, "COPY failed: file not found"))
    assert runtime.run_net(["docker", "build", "."]).returncode == 1 and len(calls) == 1


@pytest.mark.parametrize("days,today,due,left", [
    (7, 7 * 2900, True, 7), (7, 7 * 2900 + 1, False, 6), (7, 7 * 2900 + 6, False, 1),
    (1, 12345, True, 1), (0, 12345, False, 0), (None, 12345, False, 0),
])
def test_schedule_due(days, today, due, left):
    from challenge_ci.cli import schedule_due
    assert schedule_due(days, today) == (due, left)


def test_scheduled_run_not_due_is_green_and_empty(tmp_path, monkeypatch, capsys):
    from challenge_ci import cli
    (tmp_path / ".challenge-ci.yml").write_text("scheduled_rerun_days: 0\n")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert cli.main(["plan", "--repo", str(tmp_path)]) == 0
    assert '{"include": []}' in capsys.readouterr().out


def test_install_hook(tmp_path):
    import subprocess
    from challenge_ci.cli import main
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert main(["install-hook", "--repo", str(tmp_path)]) == 0
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    assert "challenge-ci validate --changed" in hook.read_text() and hook.stat().st_mode & 0o111
    assert main(["install-hook", "--repo", str(tmp_path)]) == 0           # ours: replaced quietly
    hook.write_text("#!/bin/sh\necho mine\n")
    assert main(["install-hook", "--repo", str(tmp_path)]) == 1           # someone else's: refused
    assert main(["install-hook", "--repo", str(tmp_path), "--force"]) == 0
    assert main(["install-hook", "--repo", str(tmp_path), "--pre-push"]) == 0
    assert "exec challenge-ci test" in (tmp_path / ".git" / "hooks" / "pre-push").read_text()


MULTI = ("name: x\nauthor: x\ncategory: Web\ndescription: x\nvalue: 1\ntype: zync\nflags:\n  - f{{x}}\n"
         "tags: [\"CFSS:0.3/TS:I/E:M/HSFC:N=4-7\"]\n"
         "deploy_parameters:\n{extra}  expose:\n    - {{service: web, port: 80, type: http}}\n"
         "    - {{service: ssh, port: 22, type: tcp}}\n")
MULTI_COMPOSE = {"compose.yaml": "services:\n  web:\n    image: web:1\n    networks: [default]\n  ssh:\n    image: ssh:1\n"}


@pytest.mark.parametrize("version,extra,present,absent", [
    # 0.7.5 reads show_tcp_ports and instance_group
    ("0.7.5", "", {"W-TCP-HIDDEN"}, {"E-UNKNOWN-DEPLOY-KEY"}),
    ("0.7.5", "  show_tcp_ports: true\n  instance_group: lab\n", set(), {"W-TCP-HIDDEN", "E-UNKNOWN-DEPLOY-KEY", "E-TYPE"}),
    ("0.8.0", "  show_tcp_ports: true\n", set(), {"W-TCP-HIDDEN", "E-UNKNOWN-DEPLOY-KEY"}),
    ("0.7.5", "  show_tcp_ports: \"true\"\n", {"E-TYPE", "W-TCP-HIDDEN"}, {"E-UNKNOWN-DEPLOY-KEY"}),
    # 0.7.4 does not: the keys are refused, the tcp port stays hidden
    ("0.7.4", "  show_tcp_ports: true\n", {"E-UNKNOWN-DEPLOY-KEY", "W-TCP-HIDDEN"}, set()),
    ("0.7.4", "  instance_group: lab\n", {"E-UNKNOWN-DEPLOY-KEY"}, set()),
])
def test_show_tcp_ports_follows_galvanize_version(tmp_path, version, extra, present, absent):
    diags = _validate(tmp_path, MULTI.format(extra=extra), config=f"galvanize_version: '{version}'\n", files=MULTI_COMPOSE)
    codes = {d.code for d in diags}
    assert present <= codes and not absent & codes, codes
    if version == "0.7.4" and "show_tcp_ports" in extra:
        msg = next(d for d in diags if d.code == "E-UNKNOWN-DEPLOY-KEY").message
        assert "needs Galvanize 0.7.5" in msg


def test_galvanize_version_tuple():
    assert gz.version_tuple("0.7.5") == (0, 7, 5) and gz.version_tuple("v0.7.10") > gz.version_tuple("0.7.9")
    assert gz.version_tuple("latest") > gz.version_tuple("9.9.9")


def _cross_codes(tmp_path, yml, config):
    """Repository-wide checks (names, requirements) for a one-challenge repository."""
    from challenge_ci import config as config_mod
    from challenge_ci.discovery import load_challenge
    from challenge_ci.report import Reporter
    from challenge_ci.validate import Validator

    if config is not None:
        (tmp_path / ".challenge-ci.yml").write_text(config)
    d = tmp_path / "chall"
    d.mkdir(exist_ok=True)
    (d / "challenge.yml").write_text(yml)
    cfg = config_mod.load(tmp_path)
    r = Reporter(root=tmp_path)
    ch = load_challenge(d / "challenge.yml", tmp_path)
    Validator(tmp_path, cfg, r).check_cross([ch], [ch])
    return {x.code for x in r.diagnostics}


RULES_REQ = "name: {name}\nauthor: x\ncategory: Misc\ndescription: x\nvalue: 1\ntype: standard\nflags:\n  - f{{{flag}}}\n" \
            "tags: [\"CFSS:0.3/TS:I/E:M/HSFC:N=4-7\"]\n{reqs}"


@pytest.mark.parametrize("name,reqs,missing", [
    ("Chall", "", True),
    ("Chall", "requirements: [Other]\n", True),
    ("Chall", "requirements: [Rules]\n", False),
    ("Chall", "requirements:\n  prerequisites: [Rules]\n  anonymize: true\n", False),
    ("Rules", "", False),                      # the required challenge itself is exempt
])
def test_required_requirements(tmp_path, name, reqs, missing):
    cfg = "required_requirements: [Rules]\nexternal_requirements: [Rules, Other]\n"
    codes = _cross_codes(tmp_path, RULES_REQ.format(name=name, flag=name, reqs=reqs), cfg)
    assert ("E-REQUIREMENT-MISSING" in codes) == missing, codes


def test_required_requirements_off_by_default(tmp_path):
    codes = _cross_codes(tmp_path, RULES_REQ.format(name="Chall", flag="c", reqs=""), None)
    assert "E-REQUIREMENT-MISSING" not in codes
