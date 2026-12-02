"""Build, deploy, probe and solve one challenge with the local Docker engine."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import dockerfile
from . import galvanize as gz
from .config import Config
from .discovery import Challenge
from .flags import FlagMatcher
from .report import Reporter
from .validate import solver_path

HELPER_IMAGE = os.environ.get("CHALLENGE_CI_HELPER_IMAGE", "python:3.12-alpine")
SOLVER_IMAGE_DEFAULT = os.environ.get("CHALLENGE_CI_SOLVER_IMAGE", "ghcr.io/polycyber/challenge-ci-solver:1")
SOLVER_DOCKERFILE = Path(__file__).parent / "solver" / "Dockerfile"
TAIL = 60
# Seconds a website may answer with Traefik's own 404/502/504 after it is up,
# while Traefik registers its route, before E-ROUTING is reported.
ROUTE_GRACE = int(os.environ.get("CHALLENGE_CI_ROUTE_GRACE", "30"))


@dataclass
class RunResult:
    returncode: int
    output: str
    timed_out: bool = False


def run(cmd: list[str], *, timeout: int | None = None, cwd: Path | None = None, input: str | None = None,
        env: dict[str, str] | None = None) -> RunResult:
    try:
        p = subprocess.run(cmd, cwd=cwd, input=input, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **(env or {})}, errors="replace")
        return RunResult(p.returncode, (p.stdout or "") + (p.stderr or ""))
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return RunResult(124, out + err, timed_out=True)


# Failures caused by the network or a registry, not by the challenge: retried.
_NETWORK_ERROR = re.compile(
    r"TLS handshake timeout|i/o timeout|connection reset by peer|connection refused.*registry|"
    r"Temporary failure in name resolution|no such host|net/http: request canceled|"
    r"toomanyrequests|429 Too Many Requests|unexpected EOF|502 Bad Gateway|503 Service Unavailable|"
    r"504 Gateway Time-?out|server misbehaving|context deadline exceeded|failed to do request",
    re.IGNORECASE)
NETWORK_RETRIES = int(os.environ.get("CHALLENGE_CI_NETWORK_RETRIES", "2"))


def run_net(cmd: list[str], *, retries: int | None = None, on_retry=None, **kw) -> RunResult:
    """run(), retried with a back-off when the failure looks like a network/registry problem."""
    attempts = 1 + (NETWORK_RETRIES if retries is None else retries)
    for attempt in range(1, attempts + 1):
        res = run(cmd, **kw)
        if res.returncode == 0 or res.timed_out or not _NETWORK_ERROR.search(res.output) or attempt == attempts:
            return res
        wait = 10 * attempt
        if on_retry:
            on_retry(f"network problem ({_NETWORK_ERROR.search(res.output).group(0)}), retrying in {wait}s "
                     f"(attempt {attempt + 1}/{attempts})")
        time.sleep(wait)
    return res


def build_cache_args(scope: str) -> tuple[str, str] | None:
    """(--cache-from, --cache-to) values for CHALLENGE_CI_BUILD_CACHE, or None when caching is off.

    gha          GitHub Actions cache (the workflow exposes its runtime token);
    local:<dir>  a directory, e.g. for a self-hosted runner or local runs.
    """
    spec = os.environ.get("CHALLENGE_CI_BUILD_CACHE", "").strip()
    if spec == "gha":
        return f"type=gha,scope={scope}", f"type=gha,mode=max,scope={scope}"
    if spec.startswith("local:"):
        d = Path(spec[6:]).expanduser() / scope
        return f"type=local,src={d}", f"type=local,dest={d},mode=max"
    return None


def tail(text: str, n: int = TAIL) -> str:
    lines = text.rstrip().splitlines()
    if len(lines) <= n:
        return "\n".join(lines)
    return f"[... {len(lines) - n} earlier lines]\n" + "\n".join(lines[-n:])


def docker_available() -> str | None:
    if not shutil.which("docker"):
        return "the docker command is not installed"
    r = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=30)
    if r.returncode != 0:
        return "the Docker engine is not reachable: " + r.output.strip().splitlines()[-1] if r.output.strip() else "docker info failed"
    r = run(["docker", "compose", "version"], timeout=30)
    if r.returncode != 0:
        return "the Docker Compose plugin (docker compose) is not installed"
    return None


def image_exists(image: str) -> bool:
    return run(["docker", "image", "inspect", image], timeout=60).returncode == 0


# ── build-failure heuristics ─────────────────────────────────────────────────

_BUILD_HINTS = [
    (re.compile(r"failed to compute cache key: .*not found|COPY failed|no such file or directory", re.I),
     "A COPY/ADD source is missing. Paths in the Dockerfile are relative to the build context, which is the "
     "challenge directory (or the compose build context). Check the spelling and case of the path."),
    (re.compile(r"pull access denied|repository does not exist|manifest unknown|not found: manifest", re.I),
     "A base image (FROM) or image could not be pulled: check its name and tag, and that it is public."),
    (re.compile(r"exec format error|no match for platform", re.I),
     "The image was built for another CPU architecture. The event servers and CI run linux/amd64; "
     "do not pin --platform to arm64 in FROM."),
    (re.compile(r"Temporary failure resolving|Could not resolve|network is unreachable", re.I),
     "The build could not reach the network (package mirror down?). Re-run the job; if it persists, pin a mirror."),
    (re.compile(r"E: Unable to locate package|No matching distribution found|ERROR: Could not find a version", re.I),
     "A package could not be installed: check the package name/version for the base image you use."),
    (re.compile(r"returned a non-zero code|did not complete successfully: exit code", re.I),
     "A RUN step failed; its own output is just above the error line."),
]


def _build_error_line(output: str) -> str:
    """The 'ERROR: ...' line BuildKit prints, as a short suffix."""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith(("ERROR:", "failed to solve:", "error:")):
            return ": " + line.removeprefix("ERROR:").strip()[:300]
    return ""


def build_hint(output: str) -> str:
    for rx, hint in _BUILD_HINTS:
        if rx.search(output):
            return hint
    return "Build the image locally with the same command to reproduce the error."


# ── the pipeline for one challenge ───────────────────────────────────────────

@dataclass
class ChallengeRun:
    root: Path
    cfg: Config
    ch: Challenge
    r: Reporter
    keep: bool = False
    stages: set[str] = field(default_factory=lambda: {"build", "deploy", "solve"})
    project: str = ""
    workdir: Path | None = None
    deployment: gz.Deployment | None = None
    built_images: list[str] = field(default_factory=list)
    extra_networks: list[str] = field(default_factory=list)
    results: dict[str, str] = field(default_factory=dict)   # stage -> passed|failed|skipped (reason)
    second_projects: list = field(default_factory=list)
    footprint: dict[str, Any] | None = None
    genv: Any = None              # GalvanizeEnv when deploy_engine is galvanize
    gdeployed: Any = None
    compose_file: Any = None
    startup_seconds: float = 0.0

    def __post_init__(self) -> None:
        slug = re.sub(r"[^a-z0-9]+", "-", self.ch.rel.lower()).strip("-")[-40:].strip("-") or "chall"
        self.project = f"ci-{slug}-{secrets.token_hex(3)}"
        self.stages -= self.cfg.skipped_stages(self.ch.rel)
        self.timeouts = self.cfg.timeouts_for(self.ch.rel)

    # convenience
    def err(self, code: str, msg: str, **kw: Any) -> None:
        kw.setdefault("file", self.ch.file)
        if getattr(self, "_context", ""):
            msg = f"{self._context}: {msg}"
        self.r.error(code, msg, challenge=self.ch.label, **kw)

    def warn(self, code: str, msg: str, **kw: Any) -> None:
        kw.setdefault("file", self.ch.file)
        self.r.warning(code, msg, challenge=self.ch.label, **kw)

    def note(self, code: str, msg: str, **kw: Any) -> None:
        kw.setdefault("file", self.ch.file)
        self.r.notice(code, msg, challenge=self.ch.label, **kw)

    @property
    def data(self) -> dict[str, Any]:
        return self.ch.data

    @property
    def params(self) -> dict[str, Any]:
        return self.data.get("deploy_parameters") or {}

    @property
    def instanced(self) -> bool:
        return self.data.get("type") == "zync"

    def execute(self) -> bool:
        self.workdir = Path(tempfile.mkdtemp(prefix=f"{self.project}-"))
        try:
            return self._execute()
        except Exception as exc:  # a bug in challenge-ci must not look like the author's fault
            import traceback
            self.err("E-INTERNAL", f"challenge-ci itself crashed: {exc!r}",
                     hint="This is a bug in the pipeline, not necessarily in your challenge. Report it to the CI maintainers "
                          "with a link to this run.", details=traceback.format_exc())
            if not self.keep:
                self.cleanup()
            return False

    def _execute(self) -> bool:
        ok = True
        try:
            if self.instanced:
                for stage, fn in (("build", self.build), ("deploy", self.deploy)):
                    if stage not in self.stages:
                        self.results[stage] = "skipped (disabled for this challenge in .challenge-ci.yml)"
                        if stage == "build":
                            continue
                        self.results["solve"] = "skipped (needs deploy)"
                        return ok
                    self.r.step(f"[{self.ch.label}] {stage}")
                    if not fn():
                        # The first instance worked; only isolation or restart failed.
                        first_ok = stage == "deploy" and self.startup_seconds > 0
                        self.results[stage] = "passed" if first_ok else "failed"
                        ok = False
                        break
                    self.results[stage] = "passed"
            if ok and "solve" in self.stages:
                res = self.solve()
                if res is None:
                    self.results["solve"] = "skipped (no solver)"
                else:
                    self.results["solve"] = "passed" if res else "failed"
                    ok = ok and res
            elif "solve" not in self.results:
                self.results["solve"] = "skipped" if ok else "skipped (an earlier stage failed)"
        finally:
            if not self.keep:
                self.cleanup()
            else:
                self.r.step(f"[{self.ch.label}] --keep: leaving project {self.project} running. "
                            f"Remove it with: docker compose -p {self.project} down -v")
        return ok

    # ── build ─────────────────────────────────────────────────────────────
    def build(self) -> bool:
        try:
            compose = gz.resolve_compose(self.ch.dir, self.params)
        except gz.GalvanizeError as e:
            self.err(e.code, e.message, hint=e.hint)
            return False
        self.compose = compose
        playbook = gz.effective_playbook(self.data, compose)
        self.tag_injections: dict[str, str] = {}
        built_any = False

        # Like challenges.sh: a challenge with a compose file is built with
        # docker compose build (which tags every build: service); otherwise
        # its Dockerfile is built with the deploy_parameters.image tag.
        # Builds always come from the compose file on disk (like challenges.sh),
        # even when Galvanize deploys an inline compose_definition.
        build_compose = compose if compose is not None and compose.file is not None else None
        if build_compose is None and compose is not None:
            try:
                build_compose = gz.resolve_compose(
                    self.ch.dir, {k: v for k, v in self.params.items() if k != "compose_definition"})
            except gz.GalvanizeError:
                build_compose = None
        if build_compose is not None and build_compose.file is not None and gz.compose_build_targets(build_compose):
            compose = build_compose
            targets = gz.compose_build_targets(compose)
            override: dict[str, Any] = {"services": {}}
            for name, svc in targets.items():
                if not svc.get("image"):
                    tag = gz.injected_tag(self.ch.dir, name)
                    self.tag_injections[name] = tag
                    override["services"][name] = {"image": tag}
                cache = build_cache_args(self._cache_scope(name))
                if cache:
                    build = svc["build"] if isinstance(svc["build"], dict) else {"context": svc["build"]}
                    override["services"].setdefault(name, {})["build"] = {
                        **build, "cache_from": [cache[0]], "cache_to": [cache[1]]}
            files = ["-f", str(compose.file)]
            if override["services"]:
                ov = self.workdir / "build-tags.yml"
                ov.write_text(yaml.safe_dump(override))
                files += ["-f", str(ov)]
            cmd = ["docker", "compose", "--project-directory", str(self.ch.dir), *files, "-p", self.project,
                   "build", "--pull"]
            self.r.ok(f"building {len(targets)} compose service(s) from {compose.file.name}: {', '.join(targets)}")
            env = {"BUILDKIT_PROGRESS": "plain", "COMPOSE_PROGRESS": "plain"}
            if os.environ.get("CHALLENGE_CI_BUILDER"):
                env["BUILDX_BUILDER"] = os.environ["CHALLENGE_CI_BUILDER"]
            res = run_net(cmd, timeout=self.timeouts.build, env=env, on_retry=self.r.step)
            if res.timed_out:
                self.err("E-BUILD-TIMEOUT", f"docker compose build did not finish within {self.timeouts.build}s",
                         hint="Make the build faster (smaller base image, fewer layers) or raise timeouts.build for this challenge.",
                         details=tail(res.output))
                return False
            if res.returncode != 0:
                self.err("E-BUILD-FAILED", f"docker compose build failed for {compose.file.name}" + _build_error_line(res.output),
                         hint=build_hint(res.output),
                         details=tail(res.output, 80))
                return False
            for name, svc in targets.items():
                self.built_images.append(svc.get("image") or self.tag_injections[name])
            built_any = True
        else:
            dockerfile = _find_dockerfile(self.ch.dir)
            image = self.params.get("image")
            if dockerfile is not None and playbook in ("tcp", "http") and isinstance(image, str):
                self.r.ok(f"building {dockerfile.name} as {image}")
                cache = build_cache_args(self._cache_scope("image"))
                if cache:
                    builder = ["--builder", os.environ["CHALLENGE_CI_BUILDER"]] if os.environ.get("CHALLENGE_CI_BUILDER") else []
                    cmd = ["docker", "buildx", "build", *builder, "--load", "--pull", "--cache-from", cache[0],
                           "--cache-to", cache[1], "-t", image, "-f", str(dockerfile), str(self.ch.dir)]
                else:
                    cmd = ["docker", "build", "--pull", "-t", image, "-f", str(dockerfile), str(self.ch.dir)]
                res = run_net(cmd, on_retry=self.r.step, timeout=self.timeouts.build,
                              env={"BUILDKIT_PROGRESS": "plain", "DOCKER_BUILDKIT": "1"})
                if res.timed_out:
                    self.err("E-BUILD-TIMEOUT", f"docker build did not finish within {self.timeouts.build}s",
                             hint="Make the build faster or raise timeouts.build for this challenge.", details=tail(res.output))
                    return False
                if res.returncode != 0:
                    m = re.search(rf"{re.escape(dockerfile.name)}:(\d+)", res.output)
                    self.err("E-BUILD-FAILED", f"docker build of {dockerfile.name} failed" + _build_error_line(res.output),
                             hint=build_hint(res.output), file=dockerfile, line=int(m.group(1)) if m else None,
                             details=tail(res.output, 80))
                    return False
                self.built_images.append(image)
                built_any = True
            elif dockerfile is not None and playbook == "custom_compose":
                self.warn("W-DOCKERFILE-UNUSED", f"{dockerfile.name} is never built: the compose file has no build: section",
                          hint="Add `build: .` (and an image: name) to the service that should use this Dockerfile.",
                          file=dockerfile)
        if not built_any:
            self.r.ok("nothing to build (the deployment only uses existing images)")
        self.r.ok("build passed")
        return True

    def _cache_scope(self, part: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", self.ch.rel.lower()).strip("-") or "challenge"
        return f"{slug}-{part}"

    # ── deploy ────────────────────────────────────────────────────────────
    def deploy(self) -> bool:
        limits = dict(self.cfg.default_resource_limits or {})
        limits.update(self.params.get("resource_limits") or {})
        try:
            dep = gz.build_deployment(self.data, getattr(self, "compose", None), project=self.project, limits=limits,
                                      tag_injections=getattr(self, "tag_injections", None))
        except (gz.GalvanizeError, KeyError, ValueError) as e:
            msg = e.message if isinstance(e, gz.GalvanizeError) else str(e)
            self.err("E-DEPLOY-CONFIG", f"cannot build the deployment: {msg}")
            return False
        self.deployment = dep

        # Every image the deployment needs must exist after the build, or be
        # pullable (Galvanize deploys with pull: missing).
        for service, image in dep.images.items():
            if image_exists(image):
                continue
            res = run_net(["docker", "pull", image], timeout=600, on_retry=self.r.step)
            if res.returncode == 0:
                self.note("N-IMAGE-PULLED", f"service '{service}' uses image '{image}', which is not built from this challenge; "
                          "it was pulled from its registry")
                if dockerfile.unpinned(image):
                    self.warn("W-BASE-UNPINNED", f"service '{service}' pulls '{image}' without a fixed tag",
                              hint="Without a fixed tag the image can change between this check and the event. Pin a "
                                   "version, e.g. redis:7.4 instead of redis or redis:latest.")
                continue
            built = ", ".join(self.built_images) or "nothing"
            self.err("E-IMAGE-NOT-BUILT",
                     f"service '{service}' needs image '{image}', but the build produced {built} and the image cannot be pulled",
                     line=self.ch.line("deploy_parameters", "image") or self.ch.line("deploy_parameters"),
                     hint="The image name in challenge.yml must match the tag of an image this challenge builds: "
                          "deploy_parameters.image for tcp/http, or a compose service's image: next to its build:. "
                          "The deploy tooling builds images on the event's Docker host; nothing is pulled from a private registry.",
                     details=tail(res.output, 10))
            return False

        if self.cfg.deploy_engine == "galvanize":
            return self._deploy_galvanize()

        # External networks (other than Traefik's, which Galvanize manages)
        # would have to pre-exist on the Docker host: create them for CI.
        for net, spec in (dep.compose.get("networks") or {}).items():
            if isinstance(spec, dict) and spec.get("external"):
                real = spec.get("name", net)
                if run(["docker", "network", "inspect", real], timeout=30).returncode != 0:
                    run(["docker", "network", "create", real], timeout=30)
                    self.extra_networks.append(real)

        compose_file = self.workdir / "deploy.yml"
        compose_file.write_text(yaml.safe_dump(dep.compose, sort_keys=False))
        self.compose_file = compose_file
        self.r.group(f"compose project deployed by CI ({dep.playbook} playbook)", compose_file.read_text())
        started = time.time()
        if not self._up():
            return False
        if not self._wait_running():
            return False
        if not self._check_ports():
            return False
        self.startup_seconds = time.time() - started
        self.r.ok(f"ready in {self.startup_seconds:.0f}s")
        self._footprint()
        if not self._second_instance(limits):
            self.results["isolation"] = "failed"
            return False
        if not self._restart():
            self.results["restart"] = "failed"
            return False
        self.r.ok("deploy passed")
        return True

    # ── deployment by the real Galvanize ──────────────────────────────────
    def _deploy_galvanize(self) -> bool:
        from .galvanize_engine import GalvanizeEnv, GalvanizeEnvError
        ver = self.cfg.galvanize_version
        self.genv = GalvanizeEnv(self.cfg, self.workdir, run, run_net, step=self.r.step)
        try:
            self.genv.start([self.ch], self.root)
            indexed, skipped = self.genv.reload()
        except GalvanizeEnvError as e:
            self.err("E-GALVANIZE-ENV", f"could not run Galvanize {ver}: {e.message}",
                     hint="A CI infrastructure problem, not your challenge: re-run the job. If it persists, check "
                          "galvanize_version / galvanize_image in .challenge-ci.yml.", details=tail(e.details, 40))
            return False
        for path, reason in skipped:
            self.err("E-GALVANIZE-SKIPPED", f"Galvanize {ver} refuses this challenge: {reason}",
                     hint="This is Galvanize's own parser, the one the event runs: the challenge would not exist for "
                          "players. Fix challenge.yml or the compose file as the reason says.")
            return False
        if indexed == 0:
            self.err("E-GALVANIZE-SKIPPED", f"Galvanize {ver} did not index this challenge",
                     hint="Galvanize only indexes `type: zync` challenges with a name, category and type.")
            return False
        self.r.ok(f"Galvanize {ver} indexed the challenge")
        d = self.genv.deploy(self.ch, "ci-team-1", timeout=self.timeouts.startup + 300)
        if d.status != "running":
            logs = self.genv.logs(200)
            start = re.search(r"unable to start container process: ([^\"\\\n]*)", d.error + "\n" + logs)
            if start:
                self.err("E-CONTAINER-START", f"a container cannot start: {start.group(1).strip()}",
                         hint=_start_hint(start.group(1)), details=tail(logs, 60))
                return False
            # The containers exist but a service stops or crash-loops: say which one
            # and why, rather than "Galvanize could not deploy it".
            if d.project:
                self.project, self.compose_file = d.project, None
                if self._report_crashed():
                    return False
            self.err("E-GALVANIZE-DEPLOY", f"Galvanize {ver} could not deploy the challenge (status: {d.status or 'none'})"
                     + (f": {d.error}" if d.error else ""),
                     hint=_deploy_hint(d.error + "\n" + logs) + " (Galvanize ran its own playbook as during the event; "
                          "its Ansible output is below.)",
                     details=tail(logs, 80))
            return False
        self.gdeployed = d
        self.project, self.compose_file = d.project, None
        self.r.ok(f"Galvanize deployed it in {d.seconds:.0f}s; players get: {d.connection_info.strip() or '(no connection info)'}")
        started = time.time() - d.seconds
        if not self._wait_running() or not self._check_ports() or not self._check_player_access(d):
            return False
        self.startup_seconds = time.time() - started
        self.r.ok(f"ready in {self.startup_seconds:.0f}s")
        self._footprint()
        if not self._second_instance_galvanize():
            self.results["isolation"] = "failed"
            return False
        if not self._restart():
            self.results["restart"] = "failed"
            return False
        if not self._check_player_access(d, quiet=True):
            self.results["restart"] = "failed"
            return False
        self.r.ok("deploy passed")
        return True

    def _player_net_args(self, endpoints) -> list[str]:
        from .galvanize_engine import INSTANCER_HOST
        args = ["--network", self.genv.network, "--add-host", f"{INSTANCER_HOST}:host-gateway"]
        tip = self.genv.traefik_ip()
        for ep in endpoints:
            if ep.scheme == "http" and tip:
                args += ["--add-host", f"{ep.host}:{tip}"]
        return args

    def _check_player_access(self, d, quiet: bool = False) -> bool:
        """Connect the way a player does: through Traefik for websites, to the published port otherwise."""
        from .galvanize_engine import parse_connection_info
        endpoints = parse_connection_info(d.connection_info)
        if not endpoints:
            self.err("E-NO-CONNECTION-INFO", "Galvanize gives players no way to connect to this challenge",
                     hint="tcp: list published_ports; http: the web service must be reachable; custom_compose: add "
                          "deploy_parameters.expose for the player-facing services.")
            return False
        probe = (
            "import socket,sys\n"
            "kind,host,port=sys.argv[1],sys.argv[2],int(sys.argv[3])\n"
            "s=socket.create_connection((host,port),timeout=10)\n"
            "if kind=='http':\n"
            "  s.sendall(('GET / HTTP/1.0\\r\\nHost: %s\\r\\n\\r\\n'%host).encode())\n"
            "  d=b''\n"
            "  while len(d)<4096:\n"
            "    c=s.recv(4096)\n"
            "    if not c: break\n"
            "    d+=c\n"
            "  print(d.decode(errors='replace')[:400])\n"
            "else:\n"
            "  print('connected')\n"
        )
        args = self._player_net_args(endpoints)
        for ep in endpoints:
            # Traefik picks up new and restarted containers from Docker events, a
            # moment after they start: on a busy host the first request can beat
            # the route. Retry Traefik's own 404 and 502/504 for a while before
            # blaming the challenge.
            grace = time.time() + ROUTE_GRACE
            while True:
                res = run(["docker", "run", "--rm", *args, self._helper_image(), "python3", "-c", probe,
                           ep.scheme if ep.scheme == "http" else "tcp", ep.host, str(ep.port)], timeout=90)
                out = res.output.strip()
                first = out.splitlines()[0] if out else ""
                not_routed = res.returncode == 0 and ep.scheme == "http" and (
                    (" 404 " in first and "404 page not found" in out) or " 502 " in first or " 504 " in first)
                if not not_routed or time.time() > grace:
                    break
                time.sleep(3)
            if res.returncode != 0:
                self.err("E-PLAYER-UNREACHABLE", f"players could not connect to {ep.connection_info}",
                         hint="The service listens inside its container but is not reachable the way Galvanize "
                              "publishes it. Check that the port in challenge.yml is the one the service uses.",
                         details=tail(out, 20))
                return False
            if ep.scheme == "http":
                first = out.splitlines()[0] if out else ""
                if " 404 " in first and "404 page not found" in out:
                    self.err("E-ROUTING", f"Traefik has no route to {ep.connection_info} (404 from Traefik itself)",
                             hint="The website is not attached to Traefik: for custom_compose, list the service in "
                                  "deploy_parameters.expose with type http; do not override its networks.")
                    return False
                if " 502 " in first or " 504 " in first:
                    self.err("E-ROUTING", f"Traefik cannot reach the website behind {ep.connection_info} ({first.strip()})",
                             hint="Traefik forwards to the declared port (http_port, default 80, or expose.port) but "
                                  "nothing answers there. Make it the port the web server listens on.")
                    return False
                if not quiet:
                    self.r.ok(f"players reach {ep.url} through Traefik: {first.strip()}")
            elif not quiet:
                self.r.ok(f"players reach {ep.connection_info}")
        return True

    def _second_instance_galvanize(self) -> bool:
        if "isolation" not in self.stages:
            self.results["isolation"] = "skipped"
            return True
        if self.params.get("unique"):
            self.results["isolation"] = "n/a (unique)"
            return True
        self.r.step(f"[{self.ch.label}] isolation: Galvanize deploys it for a second team next to the first")
        main_project = self.project
        d2 = self.genv.deploy(self.ch, "ci-team-2", timeout=self.timeouts.startup + 300)
        self._context = "second instance (another team's, running next to the first)"
        try:
            if d2.status != "running":
                self.err("E-GALVANIZE-DEPLOY", f"Galvanize could not deploy it for a second team (status: {d2.status or 'none'})"
                         + (f": {d2.error}" if d2.error else ""), details=tail(self.genv.logs(120), 80))
                ok = False
            else:
                self.project = d2.project
                ok = self._wait_running() and self._check_ports() and self._check_player_access(d2, quiet=True)
                if ok:
                    self.project = main_project
                    self._context = "first instance, after a second one started next to it"
                    ok = self._wait_running() and self._check_ports() and self._check_player_access(self.gdeployed, quiet=True)
        finally:
            self.project = main_project
            self._context = ""
            if d2.status:
                self.genv.terminate(d2)
        if ok:
            self.results["isolation"] = "passed"
            self.r.ok("two teams' instances run side by side")
        else:
            self.err("E-ISOLATION", "the challenge cannot run once per team: a second instance next to the first fails "
                     "(see the error above)",
                     hint="Galvanize starts one copy of the project per team on the same Docker host. Look for state "
                          "shared between copies: volumes or networks with a fixed `name:` or `external: true`, fixed "
                          "host paths, or anything else global on the host. If one shared instance is intended, set "
                          "deploy_parameters.unique: true.")
        return ok

    def _helper_image(self) -> str:
        """Image for probes: the solver image (already needed, on ghcr) unless CHALLENGE_CI_HELPER_IMAGE is set."""
        if os.environ.get("CHALLENGE_CI_HELPER_IMAGE"):
            return os.environ["CHALLENGE_CI_HELPER_IMAGE"]
        if not getattr(self, "_helper", None):
            image = self.cfg.solver_image or SOLVER_IMAGE_DEFAULT
            if not image_exists(image) and run_net(["docker", "pull", "-q", image], timeout=600).returncode != 0:
                run(["docker", "build", "-q", "-t", image, str(SOLVER_DOCKERFILE.parent)], timeout=1200)
            self._helper = image
        return self._helper

    def _up(self) -> bool:
        res = run_net(self._compose("up", "-d", "--no-build", "--pull", "missing", "--quiet-pull"),
                      timeout=self.timeouts.startup + 300, on_retry=self.r.step)
        if res.returncode != 0:
            start = re.search(r"unable to start container process: (.*)", res.output)
            if start:
                self.err("E-CONTAINER-START", f"a container cannot start: {start.group(1).strip()}",
                         hint=_start_hint(start.group(1)), details=tail(res.output))
            else:
                self.err("E-DEPLOY-FAILED", "docker compose up failed", hint=_deploy_hint(res.output), details=tail(res.output))
            return False
        return True

    # ── a second team's instance next to the first ────────────────────────
    def _second_instance(self, limits: dict[str, Any]) -> bool:
        if "isolation" not in self.stages:
            self.results["isolation"] = "skipped"
            return True
        if self.params.get("unique"):
            self.results["isolation"] = "n/a (unique)"
            return True
        main = (self.project, self.compose_file, self.deployment)
        second = f"{self.project}-2"
        try:
            dep2 = gz.build_deployment(self.data, getattr(self, "compose", None), project=second, limits=limits,
                                       tag_injections=getattr(self, "tag_injections", None))
        except (gz.GalvanizeError, KeyError, ValueError):
            self.results["isolation"] = "skipped"
            return True
        f2 = self.workdir / "deploy-2.yml"
        f2.write_text(yaml.safe_dump(dep2.compose, sort_keys=False))
        self.r.step(f"[{self.ch.label}] isolation: a second instance next to the first, as for a second team")
        self.project, self.compose_file, self.deployment = second, f2, dep2
        self._context = "second instance (another team's, running next to the first)"
        self.second_projects.append((second, f2))
        try:
            ok = self._up() and self._wait_running() and self._check_ports()
            if ok:
                # The first instance must still be fine too.
                self.project, self.compose_file, self.deployment = main
                self._context = "first instance, after a second one started next to it"
                ok = self._wait_running() and self._check_ports()
        finally:
            self.project, self.compose_file, self.deployment = main
            self._context = ""
            run(["docker", "compose", "-p", second, "-f", str(f2), "down", "-v", "--remove-orphans", "-t", "3"], timeout=180)
        if ok:
            self.results["isolation"] = "passed"
            self.r.ok("two instances run side by side")
        else:
            self.err("E-ISOLATION", "the challenge cannot run once per team: a second instance next to the first fails "
                     "(see the error above)",
                     hint="Galvanize starts one copy of the project per team on the same Docker host. Look for state "
                          "shared between copies: volumes or networks with a fixed `name:` or `external: true`, fixed "
                          "host paths, or anything else global on the host. If one shared instance is intended, set "
                          "deploy_parameters.unique: true.")
        return ok

    # ── restart ───────────────────────────────────────────────────────────
    def _restart(self) -> bool:
        if "restart" not in self.stages:
            self.results["restart"] = "skipped"
            return True
        self.r.step(f"[{self.ch.label}] restart: the containers are restarted, as after a crash or a host reboot")
        ids = [c["Id"] for c in self._containers().values()]
        res = run(["docker", "restart", "-t", "5", *ids], timeout=180) if ids else RunResult(1, "no containers")
        self._context = "after a restart"
        try:
            ok = res.returncode == 0 and self._wait_running() and self._check_ports()
        finally:
            self._context = ""
        if ok:
            self.results["restart"] = "passed"
            self.r.ok("comes back after a restart")
        else:
            self.err("E-RESTART", "the challenge does not come back after its containers restart",
                     hint="Docker restarts crashed containers (restart: unless-stopped) and everything after a host "
                          "reboot. Make startup repeatable: do not delete or move files the service needs on its first "
                          "run, and do not rely on state that only exists before the first start.",
                     details=tail(res.output, 20))
        return ok

    # ── resource footprint ────────────────────────────────────────────────
    def _footprint(self) -> None:
        images = sorted(set(self.deployment.images.values()))
        size = 0
        for img in images:
            r = run(["docker", "image", "inspect", "-f", "{{.Size}}", img], timeout=60)
            if r.returncode == 0 and r.output.strip().isdigit():
                size += int(r.output.strip())
        time.sleep(IDLE_SECONDS)
        ids = [c["Id"] for c in self._containers().values() if c["State"]["Status"] == "running"]
        mem, cpu = 0, 0.0
        samples = 3
        for _ in range(samples):
            r = run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}\t{{.MemUsage}}", *ids], timeout=60)
            m_total, c_total = 0, 0.0
            for line in r.output.splitlines():
                parts = line.split("\t")
                if len(parts) != 2:
                    continue
                c_total += float(parts[0].strip().rstrip("%") or 0)
                m_total += parse_docker_size(parts[1].split("/")[0])
            mem = max(mem, m_total)
            cpu += c_total / samples
        cores = cpu / 100
        teams = self.cfg.expected_teams
        instances = 1 if self.params.get("unique") else (teams or 1)
        self.footprint = {"startup": self.startup_seconds, "memory": mem, "cpu": cores, "image_size": size,
                          "instances": instances if teams else None}
        line = (f"idle footprint per instance: {human_size(mem)} RAM, {cores:.2f} CPU cores, "
                f"{human_size(size)} of images, ready in {self.startup_seconds:.0f}s")
        if teams:
            line += (f"; for {instances} instance(s) ({'one shared' if instances == 1 else f'{teams} teams'}): "
                     f"{human_size(mem * instances)} RAM, {cores * instances:.1f} cores")
        self.r.ok(line)
        b = self.cfg.budgets or {}
        from .config import parse_size
        checks = [("memory", mem, parse_size(b["memory"]) if "memory" in b else None, human_size),
                  ("cpu", cores, b.get("cpu"), lambda v: f"{v:.2f} cores"),
                  ("image_size", size, parse_size(b["image_size"]) if "image_size" in b else None, human_size),
                  ("startup", self.startup_seconds, b.get("startup"), lambda v: f"{v:.0f}s")]
        for key, value, limit, fmt in checks:
            if limit is not None and value > limit:
                self.warn("W-BUDGET", f"{key.replace('_', ' ')} per instance is {fmt(value)}, over the budget of {fmt(limit)}",
                          hint="The event runs one instance per team on shared hosts. Reduce it (smaller base image, fewer "
                               "workers/processes, lazy start) or agree on an exception with the infrastructure team "
                               "(budgets in .challenge-ci.yml).")

    def _compose(self, *args: str) -> list[str]:
        if self.compose_file is None:   # deployed by Galvanize: address the project by name
            return ["docker", "compose", "-p", self.project, *args]
        return ["docker", "compose", "-p", self.project, "-f", str(self.compose_file), *args]

    def _containers(self) -> dict[str, dict[str, Any]]:
        res = run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={self.project}", "-q"], timeout=30)
        ids = res.output.split()
        if not ids:
            return {}
        res = run(["docker", "inspect", *ids], timeout=60)
        try:
            items = json.loads(res.output)
        except json.JSONDecodeError:
            return {}
        return {c["Config"]["Labels"].get("com.docker.compose.service", c["Name"]): c for c in items}

    def _logs(self, service: str) -> str:
        return run(self._compose("logs", "--no-color", "--tail", str(TAIL), service), timeout=60).output

    def _crash_error(self, name: str, c: dict[str, Any], endpoint_services: set[str]) -> bool:
        """Report a container that was OOM-killed, exited or restarts; True when reported."""
        st = c["State"]
        if st.get("OOMKilled"):
            mem = (self.cfg.default_resource_limits or {}).get("memory") or (self.params.get("resource_limits") or {}).get("memory")
            self.err("E-CONTAINER-OOM", f"service '{name}' was killed for using too much memory" + (f" (limit {mem})" if mem else ""),
                     hint="Reduce the memory the service needs, or set deploy_parameters.resource_limits.memory "
                          "(the event applies the same limit).", details=self._logs(name))
            return True
        restarts = c.get("RestartCount", 0)
        if st["Status"] in ("exited", "dead", "restarting") or restarts > 0:
            code = st.get("ExitCode")
            if st["Status"] == "exited" and code == 0 and name not in endpoint_services and restarts == 0:
                return False  # one-shot helper (init/seed) that finished fine
            what = "keeps restarting" if restarts > 0 or st["Status"] == "restarting" else f"exited with code {code}"
            self.err("E-CONTAINER-EXITED", f"service '{name}' {what} instead of staying up",
                     hint=_exit_hint(code, self._logs(name)), details=self._logs(name))
            return True
        return False

    def _report_crashed(self) -> bool:
        endpoint_services = {e.service for e in self.deployment.endpoints}
        return any(self._crash_error(name, c, endpoint_services) for name, c in self._containers().items())

    def _wait_running(self) -> bool:
        deadline = time.time() + self.timeouts.startup
        endpoint_services = {e.service for e in self.deployment.endpoints}
        while True:
            containers = self._containers()
            pending = []
            for name, c in containers.items():
                st = c["State"]
                if self._crash_error(name, c, endpoint_services):
                    return False
                if st["Status"] == "exited":
                    continue  # one-shot helper that finished fine
                health = (st.get("Health") or {}).get("Status")
                if health == "unhealthy":
                    last = ((st.get("Health") or {}).get("Log") or [{}])[-1].get("Output", "")
                    self.err("E-CONTAINER-UNHEALTHY", f"service '{name}' reports unhealthy (its healthcheck fails)",
                             hint="Check the healthcheck command in your compose file / Dockerfile; its last output is below.",
                             details=f"healthcheck output:\n{last}\n\nlogs:\n{self._logs(name)}")
                    return False
                if st["Status"] != "running" or health == "starting":
                    pending.append(f"{name} ({health or st['Status']})")
            if containers and not pending:
                self.r.ok("containers running: " + ", ".join(sorted(containers)))
                return True
            if time.time() > deadline:
                self.err("E-STARTUP-TIMEOUT", f"containers not ready after {self.timeouts.startup}s: {', '.join(pending) or 'none created'}",
                         hint="If the service is just slow to start, raise timeouts.startup for this challenge in .challenge-ci.yml.",
                         details="\n".join(self._logs(n) for n in containers))
                return False
            time.sleep(2)

    def _listening(self, container_id: str) -> tuple[list[tuple[str, int, str]], str]:
        """Sockets listening in the container's network namespace: (address, port, proto)."""
        cmd = ["docker", "run", "--rm", "--network", f"container:{container_id}", self._helper_image(),
               "sh", "-c", "for f in tcp tcp6 udp udp6; do echo \"## $f\"; cat /proc/net/$f 2>/dev/null; done"]
        res = run(cmd, timeout=120)
        if res.returncode != 0:
            return [], res.output
        return parse_proc_net(res.output), ""

    def _check_ports(self) -> bool:
        dep = self.deployment
        containers = self._containers()
        if not dep.endpoints:
            self.warn("W-NO-ENDPOINT", "the deployment declares no player-facing port, so nothing could be checked or solved over the network",
                      hint="tcp: list published_ports; http: set http_port; custom_compose: add deploy_parameters.expose.")
            return True
        ok = True
        failed_services: set[str] = set()
        deadline = time.time() + self.timeouts.startup
        for ep in dep.endpoints:
            c = containers.get(ep.service)
            if c is None:
                self.err("E-ENDPOINT-SERVICE", f"endpoint service '{ep.service}' has no container")
                ok = False
                continue
            loopback_since = None
            while True:
                socks, error = self._listening(c["Id"])
                if error:
                    self.warn("W-PORT-PROBE", f"could not inspect the sockets of '{ep.service}'", details=tail(error, 10))
                    break
                matches = [s for s in socks if s[1] == ep.port and s[2] == ep.protocol]
                public = [s for s in matches if not _loopback(s[0])]
                if public:
                    self.r.ok(f"{ep.service} listens on {ep.protocol}/{ep.port} ({public[0][0]})")
                    break
                if matches and loopback_since is None:
                    loopback_since = time.time()
                if matches and time.time() > loopback_since + 5:
                    addr = matches[0][0]
                    self.err("E-PORT-LOOPBACK", f"service '{ep.service}' listens on {addr}:{ep.port}, which only accepts connections "
                             "from inside its own container", line=self.ch.line(*self._port_path(ep)), hint="Bind to 0.0.0.0 (all interfaces) instead of 127.0.0.1/localhost, "
                             "e.g. app.run(host=\"0.0.0.0\"), socat TCP-LISTEN:PORT,fork,reuseaddr, or `--bind 0.0.0.0`.")
                    ok = False
                    failed_services.add(ep.service)
                    break
                if time.time() > deadline:
                    other = sorted({f"{s[2]}/{s[1]}" for s in socks if not _loopback(s[0])})
                    where = self._port_source(ep)
                    self.err("E-PORT-NOT-LISTENING",
                             f"service '{ep.service}' is not listening on {ep.protocol}/{ep.port} (declared in {where.split(' line')[0]})",
                             line=self.ch.line(*self._port_path(ep)),
                             hint=(f"It listens on: {', '.join(other)}. " if other else "It listens on no port at all. ") +
                                  "Make the declared port match the one the server actually uses.",
                             details=self._logs(ep.service))
                    ok = False
                    failed_services.add(ep.service)
                    break
                time.sleep(2)
            # undeclared public listeners on endpoint services
        for name, c in containers.items():
            if c["State"]["Status"] != "running":
                continue
            socks, _ = self._listening(c["Id"])
            declared = {(e.port, e.protocol) for e in dep.endpoints if e.service == name}
            extra = sorted({(s[1], s[2]) for s in socks if not _loopback(s[0]) and (s[1], s[2]) not in declared and s[2].startswith("tcp")})
            if extra and name in {e.service for e in dep.endpoints} and name not in failed_services:
                self.note("N-PORT-UNDECLARED", f"service '{name}' also listens on {', '.join(f'{p[1]}/{p[0]}' for p in extra)}, "
                          "which players cannot reach", hint="Fine if internal; if players need it, declare it too.")
            # EXPOSE in the image vs declared
            exposed = set((c.get("Config") or {}).get("ExposedPorts") or {})
            want = {f"{e.port}/{e.protocol}" for e in dep.endpoints if e.service == name}
            if want and exposed and not want & exposed:
                self.note("N-EXPOSE-MISMATCH", f"image of '{name}' EXPOSEs {', '.join(sorted(exposed))} but challenge.yml declares "
                          f"{', '.join(sorted(want))}", hint="Keep the Dockerfile's EXPOSE in line with challenge.yml so reviewers see the real port.")
        if not ok:
            return False
        # Reachability from another container (what the solver will see).
        for ep in dep.endpoints:
            if ep.protocol != "tcp":
                continue
            net = self._network_of(containers[ep.service])
            probe = (
                "import socket,sys\n"
                f"s=socket.create_connection(('{self._address_of(containers[ep.service], net) or ep.service}',{ep.port}),timeout=10)\n"
                + ("s.sendall(b'GET / HTTP/1.0\\r\\nHost: x\\r\\n\\r\\n');d=s.recv(64);print(d.split(b'\\r\\n')[0].decode(errors='replace'))\n"
                   if ep.kind == "http" else "print('connected')\n")
            )
            res = run(["docker", "run", "--rm", "--network", net, self._helper_image(), "python3", "-c", probe], timeout=60)
            if res.returncode != 0:
                self.err("E-PORT-UNREACHABLE", f"{ep.service}:{ep.port} accepts no connection from another container",
                         line=self.ch.line(*self._port_path(ep)),
                         hint="The port listens but connections fail: check firewall rules inside the container or a crash on connect.",
                         details=tail(res.output, 20) + "\n\nservice logs:\n" + self._logs(ep.service))
                return False
            if ep.kind == "http":
                first = res.output.strip().splitlines()[-1] if res.output.strip() else ""
                if not first.startswith("HTTP/"):
                    self.err("E-HTTP-NOT-HTTP", f"{ep.service}:{ep.port} is declared as a website but does not answer HTTP (got {first[:60]!r})",
                             line=self.ch.line(*self._port_path(ep)),
                             hint="Use the tcp playbook (published_ports) for raw TCP services, or fix http_port.")
                    return False
                self.r.ok(f"{ep.service}:{ep.port} answers HTTP: {first}")
            else:
                self.r.ok(f"{ep.service}:{ep.port} accepts TCP connections")
        return True

    def _port_path(self, ep: gz.Endpoint) -> tuple:
        pb = self.deployment.playbook
        if pb == "tcp":
            return ("deploy_parameters", "published_ports")
        if pb == "http":
            return ("deploy_parameters", "http_port") if "http_port" in self.params else ("playbook_name",)
        return ("deploy_parameters", "expose")

    def _port_source(self, ep: gz.Endpoint) -> str:
        pb = self.deployment.playbook
        if pb == "tcp":
            return "deploy_parameters.published_ports"
        if pb == "http":
            return "deploy_parameters.http_port" if "http_port" in self.params else "the http playbook default (http_port: 80)"
        return "deploy_parameters.expose"

    def _address_of(self, container: dict[str, Any], net: str) -> str:
        return (((container.get("NetworkSettings") or {}).get("Networks") or {}).get(net) or {}).get("IPAddress") or ""

    def _network_of(self, container: dict[str, Any]) -> str:
        nets = list(((container.get("NetworkSettings") or {}).get("Networks") or {}).keys())
        for n in nets:
            if n.startswith(self.project):
                return n
        return nets[0] if nets else "bridge"

    # ── solve ─────────────────────────────────────────────────────────────
    def solve(self) -> bool | None:
        script = solver_path(self.ch)
        if script is None:
            self.r.ok("no solver script (solution/solve.py, solution/solve.sh or healthcheck:), skipping the solve stage")
            return None
        rel_script = script.relative_to(self.ch.dir)
        self.r.step(f"[{self.ch.label}] solve ({rel_script})")
        matcher = FlagMatcher.from_challenge(self.data)
        if self.cfg.mask_flags:
            for f in matcher.static_values():
                self.r.mask(f)

        # Copy the challenge so the solver can write next to itself without
        # touching the checkout.
        work = self.workdir / "challenge"
        shutil.copytree(self.ch.dir, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        image = self._solver_image(work / rel_script.parent)
        if image is None:
            return False

        env = {"CHALLENGE_DIR": "/challenge", "CHALLENGE_NAME": self.ch.name, "CHALLENGE_CATEGORY": self.ch.category,
               "CI": "true", "PYTHONUNBUFFERED": "1", "TERM": "dumb", "PWNLIB_NOTERM": "1"}
        args: list[str] = []
        net_args: list[str] = []
        if self.gdeployed is not None:
            # Deployed by Galvanize: the solver gets what players get.
            from .galvanize_engine import parse_connection_info
            peps = parse_connection_info(self.gdeployed.connection_info)
            if peps:
                endpoints = [{"service": "", "host": e.host, "port": e.port, "protocol": "tcp",
                              "type": "http" if e.scheme == "http" else "tcp", "scheme": e.scheme, "url": e.url,
                              "connection_info": e.url if e.scheme == "http" else e.connection_info} for e in peps]
                first = endpoints[0]
                env.update({"CONNECTION_INFO": "\n".join(e["connection_info"] for e in endpoints),
                            "CHALLENGE_HOST": first["host"], "CHALLENGE_PORT": str(first["port"]),
                            "CHALLENGE_URL": first["url"], "CHALLENGE_ENDPOINTS": json.dumps(endpoints),
                            "SOLVER_HOST": "solver"})
                args = [first["host"], str(first["port"])]
                net_args = self._player_net_args(peps)
                net_args[2:2] = ["--network-alias", "solver"]
                # Also join the challenge's own networks (compose projects), so its
                # containers can call the solver back as $SOLVER_HOST.
                nets = []
                for c in self._containers().values():
                    for n in ((c.get("NetworkSettings") or {}).get("Networks") or {}):
                        if n not in nets and n not in ("bridge", "host", "none", self.genv.network):
                            nets.append(n)
                self._extra_solver_nets = nets
        elif self.deployment and self.deployment.endpoints:
            containers = self._containers()
            endpoints = []
            nets: list[str] = []
            for ep in self.deployment.endpoints:
                endpoints.append({"service": ep.service, "host": ep.service, "port": ep.port, "protocol": ep.protocol,
                                  "type": ep.kind, "scheme": ep.scheme, "url": ep.url(ep.service),
                                  "connection_info": ep.connection_info(ep.service)})
                if ep.service in containers:
                    n = self._network_of(containers[ep.service])
                    if n not in nets:
                        nets.append(n)
            first = endpoints[0]
            ci = "\n".join(e["connection_info"] for e in endpoints)
            env.update({"CONNECTION_INFO": ci, "CHALLENGE_HOST": first["host"], "CHALLENGE_PORT": str(first["port"]),
                        "CHALLENGE_URL": first["url"], "CHALLENGE_ENDPOINTS": json.dumps(endpoints)})
            # Positional HOST PORT, the convention existing solvers already use
            # (`host = sys.argv[1] ... port = sys.argv[2]`).
            args = [first["host"], str(first["port"])]
            if nets:
                # The alias lets the challenge call the solver back (XSS bots,
                # SSRF, reverse shells): the solver listens, the challenge
                # connects to $SOLVER_HOST.
                net_args = ["--network", nets[0], "--network-alias", "solver"]
                env["SOLVER_HOST"] = "solver"
                self._extra_solver_nets = nets[1:]
        if script.suffix == ".py":
            entry = ["python3", f"/challenge/{rel_script.as_posix()}"]
        elif script.suffix == ".sh":
            entry = ["bash", f"/challenge/{rel_script.as_posix()}"]
        else:
            entry = [f"/challenge/{rel_script.as_posix()}"]
        req = work / rel_script.parent / "requirements.txt"
        shell = ""
        if req.is_file():
            shell = f"pip install --quiet --disable-pip-version-check -r /challenge/{(rel_script.parent / 'requirements.txt').as_posix()} >&2 && "

        attempts = max(1, int(self.cfg.override_for(self.ch.rel).get("solve_attempts", self.cfg.solve_attempts)))
        last_reason = ""
        for attempt in range(1, attempts + 1):
            name = f"{self.project}-solver-{attempt}"
            cmd = ["docker", "create", "--name", name, *net_args, "-w", f"/challenge/{rel_script.parent.as_posix()}"]
            for k, v in env.items():
                cmd += ["-e", f"{k}={v}"]
            quoted = " ".join(_shq(a) for a in entry + args)
            cmd += [image, "sh", "-c", f"{shell}exec {quoted}"]
            res = run(cmd, timeout=60)
            if res.returncode != 0:
                self.err("E-SOLVER-START", "could not create the solver container", details=tail(res.output, 20))
                return False
            # Copy the challenge in rather than bind-mounting it: when
            # challenge-ci itself runs in a container (local container mode,
            # act, self-hosted runners), the Docker daemon cannot see this
            # process's temporary directory. `work` is named "challenge", so
            # copying it into / yields /challenge.
            res = run(["docker", "cp", str(work), f"{name}:/"], timeout=300)
            if res.returncode != 0:
                self.err("E-SOLVER-START", "could not copy the challenge into the solver container", details=tail(res.output, 20))
                run(["docker", "rm", "-f", name], timeout=30)
                return False
            for n in getattr(self, "_extra_solver_nets", []):
                run(["docker", "network", "connect", "--alias", "solver", n, name], timeout=30)
            started = time.time()
            res = run(["docker", "start", "-a", name], timeout=self.timeouts.solve)
            elapsed = time.time() - started
            if res.timed_out:
                run(["docker", "kill", name], timeout=30)
            stdout_text, combined = _container_output(name)
            run(["docker", "rm", "-f", name], timeout=30)
            combined = combined or res.output
            if res.timed_out:
                last_reason = "timeout"
                self._solver_fail("E-SOLVER-TIMEOUT", f"the solver did not finish within {self.timeouts.solve}s",
                                  "Make sure it exits after printing the flag (close sockets, no interactive() in pwntools), "
                                  "or raise timeouts.solve for this challenge.", combined, attempt, attempts, rel_script)
                continue
            code = res.returncode
            if code != 0:
                last_reason = "exit"
                self._solver_fail("E-SOLVER-FAILED", f"the solver exited with code {code} after {elapsed:.0f}s",
                                  _solver_exit_hint(combined), combined, attempt, attempts, rel_script)
                continue
            verdict = matcher.check(stdout_text)
            if verdict.ok:
                self.r.ok(f"solver printed a valid flag in {elapsed:.0f}s")
                self.r.group("solver output", tail(combined, 40))
                return True
            last_reason = "flag"
            self._solver_fail("E-SOLVER-WRONG-FLAG", verdict.message, verdict.hint, combined, attempt, attempts, rel_script)
        return False

    def _solver_fail(self, code: str, msg: str, hint: str, output: str, attempt: int, attempts: int, script: Path) -> None:
        if attempt < attempts:
            self.r.step(f"  attempt {attempt}/{attempts} failed ({msg}); retrying")
            return
        self.err(code, msg, hint=hint, file=self.ch.dir / script, details="solver output (stdout+stderr):\n" + tail(output, 60))

    def _solver_image(self, solver_dir: Path) -> str | None:
        custom = solver_dir / "Dockerfile"
        if custom.is_file():
            tag = f"{self.project}-solver"
            self.r.ok(f"building the solver image from {custom.relative_to(self.workdir / 'challenge')}")
            res = run_net(["docker", "build", "-t", tag, "-f", str(custom), str(solver_dir)], timeout=self.timeouts.build,
                          on_retry=self.r.step,
                      env={"BUILDKIT_PROGRESS": "plain"})
            if res.returncode != 0:
                self.err("E-SOLVER-IMAGE", "the solver's Dockerfile does not build", hint=build_hint(res.output),
                         file=self.ch.dir / custom.relative_to(self.workdir / "challenge"), details=tail(res.output, 60))
                return None
            self.built_images.append(tag)
            return tag
        image = self.cfg.solver_image or SOLVER_IMAGE_DEFAULT
        if image_exists(image) or run_net(["docker", "pull", "-q", image], timeout=600, on_retry=self.r.step).returncode == 0:
            return image
        # Fall back to building the default solver image shipped with the tool.
        self.r.ok(f"solver image {image} not available, building it from the bundled Dockerfile")
        res = run_net(["docker", "build", "-t", image, str(SOLVER_DOCKERFILE.parent)], timeout=1200, on_retry=self.r.step)
        if res.returncode != 0:
            self.err("E-SOLVER-IMAGE", f"could not pull or build the default solver image {image}", details=tail(res.output, 40))
            return None
        return image

    # ── cleanup ───────────────────────────────────────────────────────────
    def cleanup(self) -> None:
        if self.genv is not None:
            self.genv.close()
        for proj, f in self.second_projects:
            run(["docker", "compose", "-p", proj, "-f", str(f), "down", "-v", "--remove-orphans", "-t", "3"], timeout=180)
        if getattr(self, "compose_file", None):
            run(self._compose("down", "-v", "--remove-orphans", "-t", "3"), timeout=180)
        for net in self.extra_networks:
            run(["docker", "network", "rm", net], timeout=30)
        run(["docker", "rm", "-f", *[f"{self.project}-solver-{i}" for i in range(1, 6)]], timeout=30)
        if os.environ.get("GITHUB_ACTIONS") != "true":
            # Locally, drop the per-run solver image; built challenge images are kept (build cache).
            run(["docker", "image", "rm", "-f", f"{self.project}-solver"], timeout=60)
        if self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)


IDLE_SECONDS = int(os.environ.get("CHALLENGE_CI_IDLE_SECONDS", "10"))
_UNITS = {"b": 1, "kb": 1000, "kib": 1024, "mb": 1000 ** 2, "mib": 1024 ** 2, "gb": 1000 ** 3, "gib": 1024 ** 3,
          "tb": 1000 ** 4, "tib": 1024 ** 4}


def parse_docker_size(text: str) -> int:
    """'12.5MiB', '1.2GB', '0B' (docker stats) -> bytes."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([a-zA-Z]*)\s*", text)
    if not m:
        return 0
    return int(float(m.group(1)) * _UNITS.get(m.group(2).lower() or "b", 1))


def human_size(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GiB"


def _container_output(container: str) -> tuple[str, str]:
    """(stdout only, stdout and stderr interleaved) of a finished container."""
    out = subprocess.run(["docker", "logs", container], capture_output=True, text=True, errors="replace")
    both = subprocess.run(["docker", "logs", container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace")
    return out.stdout or "", both.stdout or ""


def _shq(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def _find_dockerfile(d: Path) -> Path | None:
    if (d / "Dockerfile").is_file():
        return d / "Dockerfile"
    for p in sorted(d.glob("[Dd]ockerfile*")):
        if p.is_file():
            return p
    return None


def _loopback(addr: str) -> bool:
    return addr.startswith("127.") or addr in ("::1",)


def parse_proc_net(text: str) -> list[tuple[str, int, str]]:
    """Parse /proc/net/{tcp,tcp6,udp,udp6}: listening TCP sockets and bound UDP sockets."""
    out = []
    proto = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("## "):
            proto = line[3:]
            continue
        parts = line.split()
        if len(parts) < 4 or parts[0] == "sl" or ":" not in parts[1]:
            continue
        local, state = parts[1], parts[3]
        if proto.startswith("tcp") and state != "0A":   # 0A = LISTEN
            continue
        if proto.startswith("udp") and state != "07":   # 07 = unconnected/bound
            continue
        hexaddr, hexport = local.rsplit(":", 1)
        port = int(hexport, 16)
        addr = _decode_addr(hexaddr)
        out.append((addr, port, "tcp" if proto.startswith("tcp") else "udp"))
    return out


def _decode_addr(h: str) -> str:
    if len(h) == 8:
        b = bytes.fromhex(h)[::-1]
        return ".".join(str(x) for x in b)
    if len(h) == 32:
        words = [bytes.fromhex(h[i:i + 8])[::-1].hex() for i in range(0, 32, 8)]
        full = "".join(words)
        if full == "0" * 32:
            return "::"
        if full == "0" * 31 + "1":
            return "::1"
        if full.startswith("0" * 20 + "ffff"):
            v4 = bytes.fromhex(full[24:])
            return ".".join(str(x) for x in v4)
        return ":".join(full[i:i + 4] for i in range(0, 32, 4))
    return h


def _start_hint(reason: str) -> str:
    low = reason.lower()
    if "no such file or directory" in low and "exec" in low:
        return ("The CMD/ENTRYPOINT program does not exist in the image. Check its path, that the Dockerfile COPYs it, "
                "and for scripts that the first line (#!/bin/bash...) names an interpreter present in the image "
                "and that the file has Unix (LF) line endings.")
    if "permission denied" in low:
        return "The CMD/ENTRYPOINT file is not executable: add RUN chmod +x <file> in the Dockerfile."
    if "exec format error" in low:
        return "The binary was built for another CPU architecture or the script lacks a #! line. The event runs linux/amd64."
    return "Check CMD/ENTRYPOINT in the Dockerfile."


def _deploy_hint(output: str) -> str:
    if "port is already allocated" in output or "address already in use" in output:
        return "A fixed host port is already used. Do not fix host ports; declare container ports only."
    if "network" in output and "not found" in output:
        return "The compose file uses a network that does not exist. Declare it under networks: (not external)."
    if "pull access denied" in output or "manifest unknown" in output:
        return "An image could not be pulled. Every image must be built from the challenge or public."
    if "invalid" in output.lower() and "compose" in output.lower():
        return "The compose file is invalid; run `docker compose config` locally to see why."
    return "Run the same compose project locally (see the rendered file above) to reproduce."


def _exit_hint(code: Any, logs: str) -> str:
    low = logs.lower()
    if code == 127 or "not found" in low and ("exec" in low or "sh:" in low):
        return "The container's command was not found: check CMD/ENTRYPOINT and that the binary is in the image."
    if code == 126 or "permission denied" in low:
        return "Permission denied: make the entrypoint executable (RUN chmod +x ...) or check the USER it runs as."
    if code == 137:
        return "The process was killed (code 137): out of memory or killed by a resource limit."
    if code == 139:
        return "Segmentation fault (code 139) at startup."
    if "address already in use" in low:
        return "Two processes in the container try to listen on the same port."
    if "read-only file system" in low:
        return "The service writes to a read-only filesystem (read_only: true): add a tmpfs for that path."
    if code == 0:
        return ("The main process ended normally, but a challenge service must keep running. Run the server in the "
                "foreground (no `&`, no daemon mode), e.g. CMD [\"socat\", \"TCP-LISTEN:1337,fork,reuseaddr\", \"EXEC:./chall\"].")
    return "The last log lines of the service are below."


def _solver_exit_hint(output: str) -> str:
    low = output.lower()
    if "modulenotfounderror" in low or "no module named" in low:
        mod = re.search(r"no module named '([^']+)'", low)
        return (f"The solver imports '{mod.group(1) if mod else 'a module'}', which the solver image lacks. "
                "Add it to a requirements.txt next to the solver (installed automatically), or ship a Dockerfile next to it.")
    if "connection refused" in low or "name or service not known" in low or "nodename nor servname" in low:
        return ("The solver could not connect. Read the target from the environment (CHALLENGE_HOST/CHALLENGE_PORT or "
                "CHALLENGE_URL) instead of a hard-coded localhost/IP; see the solver spec.")
    if "no such file or directory" in low:
        return "The solver opened a file that does not exist. Its working directory is the solver's own folder; the challenge is at $CHALLENGE_DIR."
    if "unrecognized arguments" in low or "the following arguments are required" in low:
        return ("The solver's argparse setup does not match how CI calls it: `solve.py HOST PORT` for instanced "
                "challenges, no arguments otherwise. Read the target from CHALLENGE_HOST/CHALLENGE_PORT, or accept "
                "those two positional arguments.")
    if "indexerror" in low and "argv" in low:
        return ("The solver reads an argument CI does not pass. CI calls `solve.py HOST PORT` for instanced challenges "
                "and `solve.py` without arguments otherwise; anything else must have a default.")
    return "Exit with code 0 once the flag is printed; the output is below."
