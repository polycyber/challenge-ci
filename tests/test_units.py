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
