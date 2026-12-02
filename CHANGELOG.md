# Changelog

All notable changes to challenge-ci. Versions follow [semantic versioning](https://semver.org/):
challenge repositories follow the major tag (`v1`), so a release that makes previously passing
challenges fail, or changes the solver contract, is a new major version.

## Unreleased

## 1.3.1

### Fixed
- With `lfs: true`, the validation job failed at checkout ("Could not scan for Git LFS files"): Git LFS
  cannot scan its history-only (`blob:none`) clone. Validation now reads the LFS pointer files; the build,
  deploy and solve jobs still fetch the LFS content.

## 1.3.0

### Added
- `required_requirements` (`.challenge-ci.yml`): challenges every other challenge must list in `requirements`,
  such as a Rules challenge; `E-REQUIREMENT-MISSING` otherwise. Off by default.

## 1.2.1

### Fixed
- `deploy_parameters.show_tcp_ports` and `instance_group`, read by Galvanize 0.7.5, are accepted instead of
  `E-UNKNOWN-DEPLOY-KEY` when `galvanize_version` is 0.7.5 or later (older versions ignore them, and the error
  now says which version they need); both are type-checked like `unique` (`E-TYPE`).

### Added
- `W-TCP-HIDDEN`: a challenge exposing a website and tcp endpoints without `show_tcp_ports: true`, whose tcp
  ports Galvanize would not show to players.
- Fixture `web/multi-endpoint-ok` (a website and a tcp port, both given to players); the fixture repositories
  deploy with Galvanize 0.7.5.

## 1.2.0

### Changed
- Default solver image: Debian 13 (`python:3.12-slim-trixie`) and the latest solver libraries:
  pwntools 4.15.1, requests 2.34.2, beautifulsoup4 4.15.0, pycryptodome 4.7.0, websocket-client 1.9.2,
  z3-solver 5.4.1.0, sympy 1.14.0. z3-solver 5's arm64 wheel needs glibc 2.38, newer than bookworm's.

### Fixed
- A service that exits under Galvanize (whose playbooks set `restart: unless-stopped`, so it
  crash-loops) is reported as `E-CONTAINER-EXITED` with its logs as soon as it restarts, instead of
  `E-GALVANIZE-DEPLOY` after the full startup timeout.
- Websites are given `CHALLENGE_CI_ROUTE_GRACE` seconds (default 30) for Traefik to register their route
  before `E-ROUTING`: on a busy host the first request could beat the route, after deploy or restart.
- Dependabot no longer proposes Python minor/major upgrades of the solver image.

## 1.1.0

### Added
- Deployment with the real Galvanize, pinned by `galvanize_version` (default 0.7.4) or the
  `galvanize-version` workflow input: Galvanize's own parser (`E-GALVANIZE-SKIPPED`, also checked by
  the plan job), playbooks and connection info, with Traefik in front (`E-ROUTING`,
  `E-PLAYER-UNREACHABLE`). The previous Python rendering stays available as `deploy_engine: emulated`.
- `W-EXPOSE-DEFAULT-NETWORK`: an http-exposed compose service without `networks:` loses the default
  network under Galvanize 0.7.x.
- Annotations stay within GitHub's limits (10 per level and step): beyond that they are grouped per
  file, with a pointer to the job summary.
- BuildKit cache for challenge images (`build-cache` input, GitHub Actions cache).
- Scheduled full re-checks every `scheduled_rerun_days` days (default 7, 0 = off).
- Retries of network and registry failures (pulls, builds, deployments).
- `challenge-ci install-hook` and `.pre-commit-hooks.yaml` for checks before each commit or push.
- Dependabot for actions, Python and Docker dependencies; actions pinned to commit SHAs.

### Fixed
- Volumes of instances are removed after a test (Galvanize's delete keeps them).

## 1.0.0

First version: challenge.yml validation (ctfcli spec, Galvanize fields, repository rules), build,
deployment, port checks, second instance, restart, resource footprint and solver, as a reusable
workflow and a command line tool with a container mode.
