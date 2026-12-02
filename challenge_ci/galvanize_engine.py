"""Deploying challenges with the real Galvanize instancer, pinned to a version.

For each challenge under test, a private environment is started next to the
challenge containers:

* a Traefik container on its own network, which the http playbook and http
  exposures attach to (`traefik_network`), so websites are reached through
  real Host-based routing as during the event;
* Galvanize itself, from ghcr.io/28pollux28/galvanize:<galvanize_version>
  plus the Docker CLI, with its own playbooks. Ansible runs inside the
  Galvanize container with `ansible_connection: local` against the Docker
  socket, instead of over SSH to a separate host.

CI then does what Zync and players do: it signs a JWT, POSTs /deploy, polls
/status for the connection info, and POSTs /terminate. The Galvanize API is
called with `docker exec ... curl` and files are passed with `docker cp`, so
this works the same when challenge-ci itself runs in a container (local
container mode, act, self-hosted runners).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from . import galvanize as gz
from .config import Config
from .discovery import Challenge

INSTANCER_HOST = "ci.test"           # instancer_host: instances are <project>.ci.test
DOCKER_SOCKET = os.environ.get("CHALLENGE_CI_DOCKER_SOCKET", "/var/run/docker.sock")
_IMAGE_REPO = "challenge-ci-galvanize"

_DOCKERFILE = """\
FROM docker:28.3-cli AS cli
FROM {base}:{version}
USER root
COPY --from=cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/libexec/docker/cli-plugins/docker-compose
# Galvanize ssh-keyscans every inventory host at startup unless it is in
# known_hosts; there is no SSH here (Ansible runs locally), so localhost gets
# a throwaway entry. A wrapper at a fixed path runs the python of Galvanize's
# Ansible venv (it has PyYAML, needed by community.docker); a symlink would not
# activate the venv.
RUN mkdir -p /root/.ssh \\
 && ssh-keygen -q -t ed25519 -N '' -f /tmp/k \\
 && echo "localhost $(cut -d' ' -f1,2 /tmp/k.pub)" > /root/.ssh/known_hosts \\
 && rm -f /tmp/k /tmp/k.pub \\
 && printf '#!/bin/sh\\nexec %s "$@"\\n' "$(ls -d /opt/pipx/venvs/ansible*/bin/python | head -n1)" > /usr/local/bin/ansible-python \\
 && chmod +x /usr/local/bin/ansible-python \\
 && /usr/local/bin/ansible-python -c "import yaml"
"""


class GalvanizeEnvError(Exception):
    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.message, self.details = message, details


@dataclass
class Deployed:
    team: str
    category: str
    name: str
    unique: bool
    project: str = ""
    status: str = ""
    connection_info: str = ""
    error: str = ""
    seconds: float = 0.0


@dataclass
class GalvanizeEnv:
    cfg: Config
    workdir: Path
    run: Any                     # runtime.run
    run_net: Any                 # runtime.run_net
    step: Any = print
    tag: str = field(default_factory=lambda: secrets.token_hex(3))
    secret: str = field(default_factory=lambda: secrets.token_hex(24))
    deployed: list[Deployed] = field(default_factory=list)
    started: bool = False

    @property
    def image(self) -> str:
        return f"{_IMAGE_REPO}:{self.cfg.galvanize_version}"

    @property
    def network(self) -> str:
        return f"ci-{self.tag}-traefik"

    @property
    def galvanize(self) -> str:
        return f"ci-{self.tag}-galvanize"

    @property
    def traefik(self) -> str:
        return f"ci-{self.tag}-traefik"

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self, challenges: list[Challenge], repo_root: Path) -> None:
        self._build_image()
        if self.run(["docker", "network", "create", self.network], timeout=60).returncode != 0:
            raise GalvanizeEnvError(f"could not create the Docker network {self.network}")
        self.started = True
        res = self.run_net(["docker", "run", "-d", "--name", self.traefik, "--network", self.network,
                            "-v", f"{DOCKER_SOCKET}:/var/run/docker.sock:ro", self.cfg.traefik_image,
                            "--providers.docker=true", "--providers.docker.exposedbydefault=false",
                            f"--providers.docker.network={self.network}",
                            "--entrypoints.web.address=:80"], timeout=600, on_retry=self.step)
        if res.returncode != 0:
            raise GalvanizeEnvError(f"could not start Traefik ({self.cfg.traefik_image})", res.output[-2000:])

        res = self.run(["docker", "create", "--name", self.galvanize, "--user", "0",
                        "-v", f"{DOCKER_SOCKET}:/var/run/docker.sock", self.image], timeout=60)
        if res.returncode != 0:
            raise GalvanizeEnvError("could not create the Galvanize container", res.output[-2000:])
        conf = self.workdir / "galvanize-config.yaml"
        conf.write_text(yaml.safe_dump(self._config(), sort_keys=False))
        tree = self._challenge_tree(challenges, repo_root)
        for src, dst in ((conf, "/app/data/config.yaml"), (tree, "/challenges")):
            res = self.run(["docker", "cp", str(src), f"{self.galvanize}:{dst}"], timeout=300)
            if res.returncode != 0:
                raise GalvanizeEnvError(f"could not copy {dst} into Galvanize", res.output[-2000:])
        self.run(["docker", "start", self.galvanize], timeout=60)
        deadline = time.time() + 60
        while time.time() < deadline:
            code, _ = self.api("GET", "/health")
            if code == 200:
                return
            if self._state() in ("exited", "dead"):
                break
            time.sleep(1)
        raise GalvanizeEnvError(f"Galvanize {self.cfg.galvanize_version} did not start", self.logs())

    def close(self) -> None:
        for d in list(self.deployed):
            try:
                self.terminate(d)
            except Exception:  # noqa: BLE001 - cleanup must go on
                pass
        for d in self.deployed:
            if d.project:
                self.run(["docker", "compose", "-p", d.project, "down", "-v", "--remove-orphans", "-t", "3"], timeout=180)
                self._remove_volumes(d.project)
        if self.started:
            self.run(["docker", "rm", "-f", self.galvanize, self.traefik], timeout=120)
            self.run(["docker", "network", "rm", self.network], timeout=60)

    def _build_image(self) -> None:
        if self.run(["docker", "image", "inspect", self.image], timeout=60).returncode == 0:
            return
        ctx = self.workdir / "galvanize-image"
        ctx.mkdir(parents=True, exist_ok=True)
        (ctx / "Dockerfile").write_text(_DOCKERFILE.format(base=self.cfg.galvanize_image, version=self.cfg.galvanize_version))
        self.step(f"preparing Galvanize {self.cfg.galvanize_version} ({self.cfg.galvanize_image})")
        res = self.run_net(["docker", "build", "-q", "-t", self.image, str(ctx)], timeout=900, on_retry=self.step)
        if res.returncode != 0:
            missing = any(m in res.output for m in ("not found", "manifest unknown", "pull access denied"))
            raise GalvanizeEnvError(
                f"could not prepare Galvanize {self.cfg.galvanize_version}"
                + (f": {self.cfg.galvanize_image}:{self.cfg.galvanize_version} does not exist" if missing else ""),
                res.output[-3000:])

    def _config(self) -> dict[str, Any]:
        limits = {k: v for k, v in (self.cfg.default_resource_limits or {}).items() if k in ("cpus", "memory", "pids_limit")}
        inst: dict[str, Any] = {
            "ansible_dir": "./data/playbooks",
            "challenge_dir": "/challenges",
            "instancer_host": INSTANCER_HOST,
            "db_path": "/tmp/deployer.sqlite",
            "deployment_ttl": "6h",
            "randomize_published_ports": True,
            "redis": {"addr": ""},
            "ansible": {"inventory": "localhost,", "private_key": "/dev/null", "user": "root"},
            "extra_deployment_parameters": {
                "traefik_network": self.network,
                "ansible_connection": "local",
                "ansible_python_interpreter": "/usr/local/bin/ansible-python",
            },
        }
        if limits:
            inst["default_resource_limits"] = limits
        return {"auth": {"jwt_secret": self.secret}, "instancer": inst}

    def _challenge_tree(self, challenges: list[Challenge], repo_root: Path) -> Path:
        """What Galvanize reads: challenge.yml and the compose files, at their paths in the repository."""
        root = Path(tempfile.mkdtemp(prefix="challenges-", dir=self.workdir))
        for ch in challenges:
            dst = root / ch.rel if ch.rel != "." else root
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ch.file, dst / ch.file.name)
            names = list(gz.COMPOSE_FILE_NAMES)
            params = ch.data.get("deploy_parameters")
            if isinstance(params, dict) and isinstance(params.get("compose_file"), str):
                names.append(params["compose_file"])
            for n in names:
                src = ch.dir / n
                if src.is_file():
                    (dst / n).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst / n)
        # `docker cp dir container:/challenges` creates /challenges from dir's content.
        return root

    def _state(self) -> str:
        return self.run(["docker", "inspect", "-f", "{{.State.Status}}", self.galvanize], timeout=30).output.strip()

    def logs(self, n: int = 80) -> str:
        return self.run(["docker", "logs", "--tail", str(n), self.galvanize], timeout=60).output

    # ── API ───────────────────────────────────────────────────────────────
    def token(self, team: str = "", category: str = "", name: str = "", role: str = "team") -> str:
        def b64(d: dict) -> bytes:
            return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).rstrip(b"=")
        head = b64({"alg": "HS256", "typ": "JWT"})
        body = b64({"team_id": team, "challenge_name": name, "category": category, "role": role,
                    "exp": int(time.time()) + 6 * 3600})
        sig = base64.urlsafe_b64encode(hmac.new(self.secret.encode(), head + b"." + body, hashlib.sha256).digest()).rstrip(b"=")
        return (head + b"." + body + b"." + sig).decode()

    def api(self, method: str, path: str, token: str | None = None, body: dict | None = None) -> tuple[int, Any]:
        cmd = ["docker", "exec", self.galvanize, "curl", "-s", "-m", "30", "-X", method, "-w", "\n%{http_code}"]
        if token:
            cmd += ["-H", f"Authorization: Bearer {token}"]
        if body is not None:
            cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
        cmd.append(f"http://127.0.0.1:8080{path}")
        res = self.run(cmd, timeout=60)
        text, _, code = res.output.rstrip().rpartition("\n")
        try:
            status = int(code)
        except ValueError:
            return 0, res.output
        try:
            return status, json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            return status, text

    def reload(self) -> tuple[int, list[tuple[str, str]]]:
        """(indexed, [(path relative to the repository, reason)]) as Galvanize sees the challenges."""
        code, data = self.api("POST", "/admin/reload-challs", self.token(role="admin"))
        if code != 200 or not isinstance(data, dict):
            raise GalvanizeEnvError(f"Galvanize refused to index the challenges (HTTP {code})", f"{data}\n{self.logs()}")
        skipped = []
        for item in data.get("skipped") or []:
            path = str(item.get("path", "")).removeprefix("/challenges/").removeprefix("/challenges")
            skipped.append((path, str(item.get("reason", ""))))
        return int(data.get("indexed") or 0), skipped

    # ── deployments ───────────────────────────────────────────────────────
    def _projects(self) -> set[str]:
        out = self.run(["docker", "ps", "-a", "--format", "{{.Label \"com.docker.compose.project\"}}"], timeout=60).output
        return {p for p in out.split() if p}

    def _crash_looping(self, projects: set[str]) -> bool:
        """A container of these compose projects has restarted, or is dead."""
        for project in projects:
            ids = self.run(["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}"],
                           timeout=30).output.split()
            if not ids:
                continue
            out = self.run(["docker", "inspect", "-f", "{{.RestartCount}} {{.State.Status}}", *ids], timeout=30).output
            for line in out.splitlines():
                count, _, status = line.strip().partition(" ")
                if (count.isdigit() and int(count) > 0) or status in ("restarting", "dead"):
                    return True
        return False

    def deploy(self, ch: Challenge, team: str, timeout: int) -> Deployed:
        unique = bool((ch.data.get("deploy_parameters") or {}).get("unique"))
        d = Deployed(team, ch.category, ch.name, unique)
        before = self._projects()
        req = {"category": ch.category, "challenge_name": ch.name}
        started = time.time()
        if unique:
            code, data = self.api("POST", "/admin/deploy", self.token(role="admin"), req)
        else:
            code, data = self.api("POST", "/deploy", self.token(team, ch.category, ch.name), req)
        if code not in (200, 202):
            d.status, d.error = "error", f"HTTP {code}: {_message(data)}"
            return d
        self.deployed.append(d)
        status_token = self.token(team or "status", ch.category, ch.name)
        deadline = time.time() + timeout
        polls = 0
        while time.time() < deadline:
            code, data = self.api("GET", "/status", status_token)
            if code == 200 and isinstance(data, dict):
                d.status = str(data.get("status") or "")
                d.connection_info = str(data.get("connection_info") or "")
                if d.status in ("running", "error"):
                    break
            polls += 1
            # Galvanize's playbooks set `restart: unless-stopped`, so a service that
            # exits is restarted forever and Galvanize can stay "starting" until the
            # timeout. Stop waiting as soon as a container of the new instance is
            # crash-looping: the caller reports which service and why.
            if polls % 3 == 0 and self._crash_looping(self._projects() - before):
                d.status = "crashed"
                break
            time.sleep(2)
        else:
            d.status = d.status or "timeout"
        d.seconds = time.time() - started
        new = sorted(self._projects() - before)
        d.project = new[0] if new else ""
        if d.status == "error":
            d.error = self._error_message(d)
        return d

    def _error_message(self, d: Deployed) -> str:
        code, data = self.api("GET", "/admin/error-deployments", self.token(role="admin"))
        if code == 200 and isinstance(data, list):
            for item in data:
                if item.get("challenge_name") == d.name and item.get("category") == d.category:
                    return str(item.get("error_message") or "")
        return ""

    def terminate(self, d: Deployed, wait: int = 120) -> None:
        req = {"category": d.category, "challenge_name": d.name}
        if d.unique:
            self.api("POST", "/admin/terminate", self.token(role="admin"), req)
        else:
            self.api("POST", "/terminate", self.token(d.team, d.category, d.name), req)
        if d in self.deployed:
            self.deployed.remove(d)
        deadline = time.time() + wait
        while d.project and time.time() < deadline and d.project in self._projects():
            time.sleep(2)
        if d.project and d.project in self._projects():
            self.run(["docker", "compose", "-p", d.project, "down", "-v", "--remove-orphans", "-t", "3"], timeout=180)
        self._remove_volumes(d.project)

    def _remove_volumes(self, project: str) -> None:
        """Galvanize's delete (docker_compose_v2 state: absent) keeps volumes: remove the project's ones."""
        if not project:
            return
        out = self.run(["docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={project}"], timeout=60).output
        vols = out.split()
        if vols:
            self.run(["docker", "volume", "rm", "-f", *vols], timeout=120)

    def traefik_ip(self) -> str:
        fmt = "{{(index .NetworkSettings.Networks \"" + self.network + "\").IPAddress}}"
        return self.run(["docker", "inspect", "-f", fmt, self.traefik], timeout=30).output.strip()


def _message(data: Any) -> str:
    if isinstance(data, dict) and data.get("message"):
        return str(data["message"])
    return str(data)[:300] if data else "no details"


@dataclass
class PlayerEndpoint:
    host: str
    port: int
    scheme: str
    url: str                  # what a solver should use in CI
    connection_info: str      # the line Galvanize gave players


def parse_connection_info(text: str) -> list[PlayerEndpoint]:
    """Galvanize's connection info, one endpoint per line, as reachable from CI.

    Websites are given as https://<project>.<instancer_host>/ (TLS terminates
    at the production Traefik); CI's Traefik serves them over plain HTTP on
    port 80, so their URL becomes http://. Other endpoints (tcp://, ssh://...)
    are published host ports on the instancer host.
    """
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("nc "):
            parts = line.split()
            if len(parts) >= 3 and parts[-1].isdigit():
                out.append(PlayerEndpoint(parts[-2], int(parts[-1]), "tcp", f"tcp://{parts[-2]}:{parts[-1]}", line))
            continue
        u = urlparse(line if "://" in line else f"tcp://{line}")
        if not u.hostname:
            continue
        if u.scheme in ("http", "https"):
            out.append(PlayerEndpoint(u.hostname, 80, "http", f"http://{u.hostname}{u.path or '/'}", line))
        elif u.port:
            out.append(PlayerEndpoint(u.hostname, u.port, u.scheme, f"{u.scheme}://{u.hostname}:{u.port}", line))
    return out
