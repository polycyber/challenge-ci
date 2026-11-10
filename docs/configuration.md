# Configuration and customisation

Everything that differs between events or repositories is set in an optional
`.challenge-ci.yml` at the root of the challenge repository. The pipeline
itself hard-codes nothing about the challenges. Unknown keys, and malformed
values, are rejected with `E-CONFIG` and the line at fault.
[`examples/.challenge-ci.yml`](../examples/.challenge-ci.yml) is a complete example.

Changing `.challenge-ci.yml` in a pull request makes CI validate **every**
challenge, so the effect of a new rule on existing challenges is visible at once.

## Settings

"Extends" means your values are added to the defaults; "replaces" means your
list is used instead of the defaults, so repeat the defaults you want to keep.

| Key | Default | Extends / replaces | Meaning |
|---|---|---|---|
| `challenges_root` | `.` | replaces | Directory searched, at any depth, for `challenge.yml` / `challenge.yaml` |
| `ignore` | `.git/**`, `.github/**`, `**/example/**`, `example/**`, `**/node_modules/**`, `.challenge-ci-tool/**` | **extends** | Glob patterns (relative to the repository root) that are not challenges |
| `categories` | `AI`, `Cryptography`, `Forensic`, `Misc`, `Network`, `OSINT`, `Programming`, `Pwn`, `Radiofrequency`, `Reverse`, `Stegano`, `Video Games`, `Web` | replaces | Accepted `category` values, exact spelling and case. `null` turns the check off |
| `extra_categories` | none | **extends** `categories` | Categories accepted on top of `categories` (the default list or your own) |
| `allowed_types` | `standard`, `dynamic`, `zync` | replaces | Accepted `type` values |
| `playbooks` | `tcp`, `http`, `custom_compose` | replaces | Accepted `playbook_name` values |
| `flag_format` | none | | Regex every static flag must match, case-insensitive, from the start (`'^polycyber\{.+\}$'`) |
| `flag_format_level` | `error` | | `error` or `warning` |
| `external_requirements` | none | | Names allowed in `requirements` although no challenge in the repository has them (e.g. a "Rules" challenge made by hand in CTFd) |
| `required_files` | none | | Files every challenge directory must contain; globs allowed, `a\|b` means either |
| `solution_dirs` | `solution`, `solutions`, `writeup`, `solve` | replaces | Directories whose files must never be listed in `files:` (they would be handed to players) |
| `require_solver` | `off` | | `off`, `warning` or `error` when a challenge has no [solver](solver-spec.md) |
| `default_resource_limits` | none | | `cpus`, `memory`, `pids_limit` for every deployment, like Galvanize's `instancer.resource_limits`. A challenge's own `deploy_parameters.resource_limits` wins, key by key |
| `traefik_network` | none | | Production Traefik network name (not reported as an unknown external network) |
| `timeouts` | `build: 1200`, `startup: 90`, `solve: 300` | per key | Seconds; give only the keys you change |
| `solve_attempts` | `1` | | Attempts before a solver failure counts |
| `mask_flags` | `true` | | Hide the challenge's flags in GitHub logs |
| `solver_image` | `ghcr.io/polycyber/challenge-ci-solver:1` | | Default image solvers run in (wins over the workflow's `solver-image` input) |
| `overrides` | none | per challenge | Settings for some challenges only, see below |

### Per-challenge overrides

`overrides` maps challenge directories (relative to the repository root, globs
allowed) to settings for those challenges only. When several patterns match,
they are applied in file order and later ones win.

| Setting | Meaning |
|---|---|
| `timeouts` | `build` / `startup` / `solve` seconds for these challenges |
| `solve_attempts` | Attempts for these challenges' solvers |
| `skip` | Stages not run: any of `build`, `deploy`, `solve` (validation always runs) |

Some settings live in `challenge.yml` itself, because they belong to the
challenge rather than to CI: `deploy_parameters.resource_limits` (also used by
Galvanize during the event) and `healthcheck:` (the solver path).

## Recipes

**Add a category to the default list** (the other 13 stay accepted):

```yaml
extra_categories: [Propolys]
```

**Use a completely different list** (only these are accepted):

```yaml
categories: [crypto, forensics, misc, network, osint, pwn, reverse, steg, web]
```

**Own list plus one more** (e.g. a list shared between repositories, plus a sponsor category):

```yaml
categories: [crypto, forensics, misc, pwn, web]
extra_categories: [Propolys]
```

**No category check at all:**

```yaml
categories: null
```

**Accept another challenge type** (e.g. the 2025 repository's `docker` type).
`allowed_types` replaces the default, so keep the standard ones. Only `zync`
challenges are built and deployed; other types are validated (and solved
offline when they have a solver):

```yaml
allowed_types: [standard, dynamic, zync, docker]
```

**Challenges in a subdirectory, and a sample challenge that is not a real one:**

```yaml
challenges_root: challenges
ignore:
  - example_challenge/**
  - templates/**
```

(Directories named `example` are always ignored, like Galvanize does.)

**Enforce the event's flag format** (a warning instead of an error during a migration):

```yaml
flag_format: '^polycyber\{.+\}$'
flag_format_level: warning
```

**Requirements on challenges that only exist in CTFd:**

```yaml
external_requirements: [Rules]
```

**Mandatory files and solvers:**

```yaml
required_files:
  - README.md
  - solution/README.md|solution.md
require_solver: warning      # error once every challenge has one
```

**Mirror production limits** (copy Galvanize's `instancer.resource_limits`),
and let one heavy challenge have more in its own `challenge.yml`:

```yaml
# .challenge-ci.yml
default_resource_limits:
  cpus: "1"
  memory: 512m
  pids_limit: 512
```

```yaml
# challenges/web/heavy/challenge.yml
deploy_parameters:
  resource_limits:
    memory: 2g
```

**A slow challenge, a flaky solver, a challenge CI cannot run:**

```yaml
overrides:
  challenges/reverse/labops:           # long build
    timeouts: {build: 2400}
  challenges/web/*-bot:                # browser bots are slow and a bit flaky
    timeouts: {startup: 180, solve: 600}
    solve_attempts: 3
  challenges/misc/needs-hardware:      # validated only
    skip: [build, deploy, solve]
  challenges/web/legacy-solver:        # solver not migrated to the spec yet
    skip: [solve]
```

**A playbook CI does not know** (a custom Galvanize playbook): allow it, and
skip the stages CI cannot reproduce for those challenges:

```yaml
playbooks: [tcp, http, custom_compose, gpu]
overrides:
  challenges/ai/*:
    skip: [deploy, solve]
```

**Own solver image** (e.g. with extra tools for every challenge):

```yaml
solver_image: ghcr.io/my-org/my-solver:2
```

A single challenge can also bring its own `requirements.txt` or `Dockerfile`
next to its solver; see the [solver spec](solver-spec.md#4-environment).

## Workflow inputs

The caller workflow (see [`examples/challenges.yml`](../examples/challenges.yml)) can pass:

| Input | Default | Meaning |
|---|---|---|
| `challenges` | changed ones | Comma-separated directories or names, or `all` |
| `ci-ref` | `v1` | challenge-ci version to run; keep it equal to the `@ref` in `uses:` |
| `max-parallel` | `6` | Challenges tested at once |
| `runs-on` | `ubuntu-latest` | Runner label (a self-hosted runner needs Docker and Compose v2) |
| `lfs` | `false` | Fetch Git LFS files |
| `repo-path` | `.` | Challenge repository directory inside the checkout |
| `tool-path` | none | Install challenge-ci from this directory of the checkout instead of `ci-repository@ci-ref` (self-test, `act`) |
| `solver-image` | from the ci repository owner | Default solver image (a repository's `solver_image` wins) |

## Environment variables

For local runs and special setups:

| Variable | Meaning |
|---|---|
| `CHALLENGE_CI_SOLVER_IMAGE` | Default solver image when the repository sets no `solver_image` |
| `CHALLENGE_CI_HELPER_IMAGE` | Image used to probe ports (default `python:3.12-alpine`) |
| `CHALLENGE_CI_DOCS` | Base URL of the docs linked from messages |
| `CHALLENGE_CI_REPORT` | Also write every diagnostic as JSON to this file (same as `--report`) |
| `NO_COLOR` | No colours in terminal output |
