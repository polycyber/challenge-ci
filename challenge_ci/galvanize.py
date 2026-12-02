"""What Galvanize would deploy for a challenge.

This mirrors Galvanize (github.com/28Pollux28/galvanize, v0.7.x) so that CI
deploys a challenge the way the instancer will during the event:

* internal/challenge/challenge.go: compose definition resolution (inline
  compose_definition > compose_file > auto-detected compose.yaml,
  compose.yml, docker-compose.yaml, docker-compose.yml), playbook defaulting
  to custom_compose, and the `expose` block.
* internal/ansible/published_ports.go: the published_ports syntax, including
  "port/hint" protocol hints such as "22/ssh".
* data/playbooks/{tcp,http,custom_compose}.yaml: the compose project each
  playbook builds.

Differences with production, on purpose: no Traefik (HTTP endpoints are
reached directly on the Docker network) and the tcp playbook's
`network_mode: bridge` is replaced by a project network so the solver can
reach the service by name. Keep this file in sync when Galvanize changes.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

COMPOSE_FILE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
DOCKER_PROTOCOLS = {"tcp", "udp", "sctp"}

# deploy_parameters keys Galvanize understands (anything else is a typo or
# dead config). env/http_port/published_ports/image are consumed by the
# playbooks, the others by Galvanize itself.
DEPLOY_PARAMETER_KEYS = {
    "image", "published_ports", "http_port", "unique", "env", "compose_definition",
    "compose_file", "expose", "resource_limits",
}
# Keys read by Galvanize itself from a given version on: list published tcp
# ports after the http endpoints in the connection info; share one instance
# between challenges.
VERSIONED_DEPLOY_PARAMETER_KEYS = {"show_tcp_ports": (0, 7, 5), "instance_group": (0, 7, 5)}


def version_tuple(version: str) -> tuple[int, ...]:
    """'0.7.5' -> (0, 7, 5); unparsable parts (e.g. 'latest', '0.8.0-rc1' suffixes) count as very new."""
    out = []
    for part in str(version).lstrip("v").split("."):
        m = re.match(r"\d+", part)
        out.append(int(m.group(0)) if m else 10**6)
    return tuple(out)


def deploy_parameter_keys(galvanize_version: str) -> set[str]:
    """The deploy_parameters keys the given Galvanize version understands."""
    v = version_tuple(galvanize_version)
    return DEPLOY_PARAMETER_KEYS | {k for k, since in VERSIONED_DEPLOY_PARAMETER_KEYS.items() if v >= since}
RESOURCE_LIMIT_KEYS = {"cpus", "memory", "pids_limit"}


class GalvanizeError(Exception):
    """A challenge Galvanize would reject or fail to deploy."""

    def __init__(self, code: str, message: str, hint: str = "", path: tuple = ()):
        super().__init__(message)
        self.code, self.message, self.hint, self.path = code, message, hint, path


# ── published_ports ──────────────────────────────────────────────────────────

@dataclass
class PortSpec:
    raw: Any
    compose: str | int            # what goes into the compose `ports:` list
    host_port: int | None         # explicit host port, if any
    container_port: int | None    # None for ranges
    protocol: str = "tcp"         # tcp | udp | sctp
    hint: str = ""                # connection-info scheme hint (ssh, http...)


def parse_port(raw: Any) -> PortSpec:
    """Parse one published_ports entry like Galvanize's splitPortHint."""
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise ValueError(f"must be a port number or a string like \"8080\", \"53/udp\" or \"22/ssh\", got {type(raw).__name__}")
    if isinstance(raw, int):
        _check_range(raw)
        return PortSpec(raw, raw, None, raw)
    text = raw.strip()
    if not text:
        raise ValueError("is an empty string")
    parts = text.split("/")
    hint = ""
    protocol = "tcp"
    base = text
    if len(parts) >= 2:
        last = parts[-1].strip().lower()
        if last in DOCKER_PROTOCOLS:
            protocol = last
            base = "/".join(parts[:-1])
            # "53/udp/dns" is not supported by Galvanize: the hint is only the last segment
        elif last:
            hint = last
            base = "/".join(parts[:-1]).strip()
            sub = base.split("/")
            if len(sub) == 2 and sub[1].lower() in DOCKER_PROTOCOLS:
                protocol = sub[1].lower()
    seg = base.split("/")[0].split(":")
    if len(seg) > 3:
        raise ValueError(f"'{raw}' has too many ':' parts")
    container = seg[-1].strip()
    host = seg[-2].strip() if len(seg) >= 2 else None
    if "-" in container:
        lo, _, hi = container.partition("-")
        if not (lo.isdigit() and hi.isdigit()):
            raise ValueError(f"'{raw}': the container port range '{container}' is not valid")
        _check_range(int(lo)), _check_range(int(hi))
        cport = None
    else:
        if not container.isdigit():
            raise ValueError(f"'{raw}': '{container}' is not a port number")
        cport = int(container)
        _check_range(cport)
    hport = None
    if host:
        if not host.isdigit():
            raise ValueError(f"'{raw}': host port '{host}' is not a number")
        hport = int(host)
        _check_range(hport)
    compose_value = base if (hint or protocol != "tcp") else text
    if hint:
        compose_value = base
    return PortSpec(raw, compose_value, hport, cport, protocol, hint)


def _check_range(port: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError(f"port {port} is outside 1-65535")


# ── expose ───────────────────────────────────────────────────────────────────

@dataclass
class Exposure:
    service: str
    port: int
    type: str       # http | tcp
    scheme: str = ""


def parse_exposures(params: dict[str, Any]) -> list[Exposure]:
    raw = params.get("expose")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise GalvanizeError("E-EXPOSE", "deploy_parameters.expose must be a list", path=("deploy_parameters", "expose"),
                             hint="Write it as a list of entries:\n  expose:\n    - service: web\n      port: 80\n      type: http")
    out = []
    for i, item in enumerate(raw):
        p = ("deploy_parameters", "expose", i)
        if not isinstance(item, dict):
            raise GalvanizeError("E-EXPOSE", f"expose[{i}] must be a mapping with service, port and type", path=p)
        unknown = set(item) - {"service", "port", "type", "scheme"}
        if unknown:
            raise GalvanizeError("E-EXPOSE", f"expose[{i}] has unknown key(s): {', '.join(sorted(map(str, unknown)))}",
                                 "Allowed keys: service, port, type (http|tcp), scheme (optional, e.g. ssh).", p)
        service = item.get("service")
        port = item.get("port")
        etype = str(item.get("type") or "").lower()
        if not isinstance(service, str) or not service:
            raise GalvanizeError("E-EXPOSE", f"expose[{i}]: missing service (the compose service name)", path=p)
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise GalvanizeError("E-EXPOSE", f"expose[{i}] ({service}): port must be a number between 1 and 65535, got {port!r}", path=p)
        if etype not in ("http", "tcp"):
            raise GalvanizeError("E-EXPOSE", f"expose[{i}] ({service}): type must be \"http\" or \"tcp\", got {item.get('type')!r}", path=p)
        out.append(Exposure(service, port, etype, str(item.get("scheme") or "")))
    return out


# ── compose resolution ───────────────────────────────────────────────────────

@dataclass
class ComposeSource:
    text: str
    origin: str               # "inline" or the file name
    file: Path | None = None
    data: dict[str, Any] = field(default_factory=dict)


def find_compose_file(chall_dir: Path) -> Path | None:
    for name in COMPOSE_FILE_NAMES:
        p = chall_dir / name
        if p.is_file():
            return p
    return None


def resolve_compose(chall_dir: Path, params: dict[str, Any]) -> ComposeSource | None:
    """The compose definition Galvanize would hand to the playbook, if any."""
    inline = params.get("compose_definition")
    if inline is not None and not isinstance(inline, str):
        fallback = find_compose_file(chall_dir) if not params.get("compose_file") else None
        extra = (f" Galvanize ignores it and uses {fallback.name} instead, so the inline version is dead config."
                 if fallback else " Galvanize ignores it, and the deployment fails.")
        raise GalvanizeError(
            "E-COMPOSE-INLINE-TYPE",
            "deploy_parameters.compose_definition is a YAML mapping, but Galvanize only accepts a string." + extra,
            "Delete compose_definition and keep the compose file next to challenge.yml (Galvanize picks it up), "
            "or write it as a block string: `compose_definition: |` followed by the compose YAML, indented.",
            ("deploy_parameters", "compose_definition"))
    if isinstance(inline, str) and inline.strip():
        return _parse_compose(inline, "inline compose_definition", None)
    explicit = params.get("compose_file")
    if explicit is not None:
        if not isinstance(explicit, str) or not explicit.strip():
            raise GalvanizeError("E-COMPOSE-FILE", "deploy_parameters.compose_file must be a relative path string",
                                 path=("deploy_parameters", "compose_file"))
        p = (chall_dir / explicit)
        if not p.is_file():
            raise GalvanizeError("E-COMPOSE-FILE", f"compose_file '{explicit}' does not exist in the challenge directory",
                                 "The path is relative to the directory holding challenge.yml.",
                                 ("deploy_parameters", "compose_file"))
        return _parse_compose(p.read_text(encoding="utf-8"), explicit, p)
    p = find_compose_file(chall_dir)
    if p:
        return _parse_compose(p.read_text(encoding="utf-8"), p.name, p)
    return None


def _parse_compose(text: str, origin: str, file: Path | None) -> ComposeSource:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise GalvanizeError("E-COMPOSE-INVALID", f"{origin} is not valid YAML{where}: {getattr(exc, 'problem', exc)}",
                             "Run `docker compose config` in the challenge directory to see the exact problem.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict) or not data["services"]:
        raise GalvanizeError("E-COMPOSE-INVALID", f"{origin} has no 'services' section",
                             "A compose file needs a top-level `services:` mapping with at least one service.")
    return ComposeSource(text, origin, file, data)


def effective_playbook(data: dict[str, Any], compose: ComposeSource | None) -> str:
    pb = data.get("playbook_name")
    if isinstance(pb, str) and pb:
        return pb
    return "custom_compose" if compose else ""


# ── deployment model ─────────────────────────────────────────────────────────

@dataclass
class Endpoint:
    service: str
    port: int
    protocol: str = "tcp"     # transport: tcp | udp
    kind: str = "tcp"         # how players reach it: tcp | http
    scheme: str = ""          # connection-info hint (ssh, http, ...)

    def connection_info(self, host: str) -> str:
        if self.kind == "http":
            return f"http://{host}:{self.port}" if self.port != 80 else f"http://{host}"
        if self.scheme and self.scheme not in ("tcp", "udp"):
            return f"{self.scheme}://{host}:{self.port}"
        return f"nc {'-u ' if self.protocol == 'udp' else ''}{host} {self.port}"

    def url(self, host: str) -> str:
        if self.kind == "http":
            return f"http://{host}:{self.port}"
        return f"{self.scheme or self.protocol}://{host}:{self.port}"


@dataclass
class Deployment:
    playbook: str
    compose: dict[str, Any]             # the compose project CI brings up
    endpoints: list[Endpoint]
    images: dict[str, str]              # service -> image the deployment needs


def resource_overrides(limits: dict[str, Any]) -> dict[str, Any]:
    """Like Galvanize's BuildResourceOverrides (v0.7.2+): deploy.resources.limits."""
    lim: dict[str, Any] = {}
    if limits.get("cpus"):
        lim["cpus"] = str(limits["cpus"])
    if limits.get("memory"):
        lim["memory"] = str(limits["memory"])
    if limits.get("pids_limit"):
        lim["pids"] = int(limits["pids_limit"])
    return {"deploy": {"resources": {"limits": lim}}} if lim else {}


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def build_deployment(data: dict[str, Any], compose: ComposeSource | None, *, project: str,
                     limits: dict[str, Any], tag_injections: dict[str, str] | None = None) -> Deployment:
    params = data.get("deploy_parameters") or {}
    playbook = effective_playbook(data, compose)
    overrides = resource_overrides(limits)
    env = {str(k): ("" if v is None else str(v)) for k, v in (params.get("env") or {}).items()}

    if playbook == "tcp":
        ports = [parse_port(p) for p in params.get("published_ports") or []]
        svc: dict[str, Any] = {
            "image": params["image"],
            "environment": env,
            # Production publishes every port on the host; CI publishes them on
            # random host ports (so parallel jobs never collide) and the solver
            # uses the project network.
            "ports": [_ci_port(p) for p in ports],
            "restart": "unless-stopped",
        }
        svc = _merge(svc, overrides)
        endpoints = [Endpoint("tcp", p.container_port, p.protocol, "http" if p.hint in ("http", "https") else "tcp", p.hint)
                     for p in ports if p.container_port]
        return Deployment(playbook, {"name": project, "services": {"tcp": svc}}, endpoints, {"tcp": params["image"]})

    if playbook == "http":
        port = int(params.get("http_port") or 80)
        svc = {
            "image": params["image"],
            "environment": {"ANSIBLE_DEPLOY_DOMAIN_NAME": f"{project}.ci.local", **env},
            "expose": [str(port)],
            "ports": [str(port)],   # random host port, handy when debugging locally
            "restart": "unless-stopped",
        }
        svc = _merge(svc, overrides)
        return Deployment(playbook, {"name": project, "services": {"web": svc}},
                          [Endpoint("web", port, "tcp", "http", "http")], {"web": params["image"]})

    if playbook == "custom_compose":
        assert compose is not None
        doc = copy.deepcopy(compose.data)
        doc["name"] = project
        services: dict[str, Any] = doc["services"]
        images: dict[str, str] = {}
        for name, svc in services.items():
            svc = svc or {}
            if "image" not in svc and tag_injections and name in tag_injections:
                svc["image"] = tag_injections[name]
            # Galvanize deploys the compose *text* on the Docker host, without
            # the challenge files: there is nothing to build from there.
            svc.pop("build", None)
            svc.pop("container_name", None)
            if overrides:
                if "deploy" in overrides:
                    svc.pop("pids_limit", None)
                svc = _merge(svc, overrides)
            # Fixed host ports would collide between parallel CI jobs; publish
            # on random host ports instead, keeping the container port.
            if isinstance(svc.get("ports"), list):
                svc["ports"] = [_randomize_host(p) for p in svc["ports"]]
            services[name] = svc
            if svc.get("image"):
                images[name] = svc["image"]
        endpoints: list[Endpoint] = []
        for exp in parse_exposures(params):
            if exp.type == "http":
                endpoints.append(Endpoint(exp.service, exp.port, "tcp", "http", exp.scheme or "http"))
            else:
                services[exp.service].setdefault("ports", [])
                services[exp.service]["ports"].append(str(exp.port))
                endpoints.append(Endpoint(exp.service, exp.port, "tcp", "tcp", exp.scheme))
        if not endpoints:
            endpoints = _guess_endpoints(services)
        # External networks other than Traefik's do not exist on the CI host;
        # they are created on the fly by the runtime (with a warning).
        return Deployment(playbook, doc, endpoints, images)

    raise GalvanizeError("E-PLAYBOOK", f"no CI support for playbook '{playbook}'")


def _ci_port(p: PortSpec) -> str:
    proto = "" if p.protocol == "tcp" else f"/{p.protocol}"
    if p.container_port is None:
        base = str(p.compose).split(":")[-1]
        return base
    return f"{p.container_port}{proto}"


def _randomize_host(port: Any) -> Any:
    if isinstance(port, int):
        return str(port)
    if isinstance(port, str):
        proto = ""
        base = port
        if "/" in port:
            base, proto = port.split("/", 1)
            proto = "/" + proto
        return base.split(":")[-1] + proto
    if isinstance(port, dict):
        port = dict(port)
        port.pop("published", None)
        port.pop("host_ip", None)
        return port
    return port


_TRAEFIK_PORT = re.compile(r"traefik\.http\.services\.[^.]+\.loadbalancer\.server\.port")


def _guess_endpoints(services: dict[str, Any]) -> list[Endpoint]:
    """Without `expose`, read endpoints from ports: and Traefik labels."""
    out = []
    for name, svc in services.items():
        for p in svc.get("ports") or []:
            target = p.get("target") if isinstance(p, dict) else str(p).split("/")[0].split(":")[-1]
            proto = (p.get("protocol") if isinstance(p, dict) else (str(p).split("/")[1] if "/" in str(p) else "tcp")) or "tcp"
            if str(target).isdigit():
                out.append(Endpoint(name, int(target), proto, "tcp"))
        labels = svc.get("labels") or {}
        items = labels.items() if isinstance(labels, dict) else (str(item).split("=", 1) for item in labels if "=" in str(item))
        for k, v in items:
            if _TRAEFIK_PORT.fullmatch(str(k)) and str(v).isdigit():
                out.append(Endpoint(name, int(v), "tcp", "http", "http"))
    return out


def compose_build_targets(compose: ComposeSource) -> dict[str, dict[str, Any]]:
    """Services of a compose file that have a build: section."""
    return {n: s for n, s in compose.data["services"].items() if isinstance(s, dict) and s.get("build")}


def injected_tag(chall_dir: Path, service: str) -> str:
    """The tag ctfd-management's challenges.sh gives a build-only service."""
    name = re.sub(r"[^a-z0-9]+", "-", chall_dir.name.lower()).strip("-")
    return f"{name}_{service}:latest"
