# Changelog

All notable changes to challenge-ci. Versions follow [semantic versioning](https://semver.org/):
challenge repositories follow the major tag (`v1`), so a release that makes previously passing
challenges fail, or changes the solver contract, is a new major version.

## Unreleased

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
