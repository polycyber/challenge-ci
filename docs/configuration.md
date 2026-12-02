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
| `required_requirements` | none | | Challenges every other challenge must list in `requirements` (e.g. a "Rules" challenge solved first); `E-REQUIREMENT-MISSING` otherwise. The challenges named here are exempt |
| `required_files` | none | | Files every challenge directory must contain; globs allowed, `a\|b` means either |
| `solution_dirs` | `solution`, `solutions`, `writeup`, `solve` | replaces | Directories whose files must never be listed in `files:` (they would be handed to players) |
| `require_solver` | `off` | | `off`, `warning` or `error` when a challenge has no [solver](solver-spec.md) |
| `default_resource_limits` | none | | `cpus`, `memory`, `pids_limit` for every deployment, like Galvanize's `instancer.resource_limits`. A challenge's own `deploy_parameters.resource_limits` wins, key by key |
| `traefik_network` | none | | Production Traefik network name (not reported as an unknown external network) |
| `timeouts` | `build: 1200`, `startup: 90`, `solve: 300` | per key | Seconds; give only the keys you change |
| `solve_attempts` | `1` | | Attempts before a solver failure counts |
| `mask_flags` | `true` | | Hide the challenge's flags in GitHub logs |
| `solver_image` | `ghcr.io/polycyber/challenge-ci-solver:1` | | Default image solvers run in (wins over the workflow's `solver-image` input) |
| `placeholders` | the PolyPwn template texts (`Nom du défi`, `Auteur·e`, `ch4nge-m3`, `si nécessaire`, `facile/moyen/dur`...), `FIXME`, `lorem ipsum`, `changeme` | replaces | Template text that must not remain in any text field (case-insensitive, whole words). `null` turns the check off |
| `required_tags` | the CFSS score: `^CFSS:\d+(\.\d+)?/TS:[A-Z]/E:[A-Z]/HSFC:[YN]=\d+-\d+$` | replaces | Tags every challenge needs: a list of `{name, pattern, example, prefix}`. `null` turns the check off |
| `expected_teams` | none | | Number of teams: the footprint report projects each challenge for that many instances (1 for `unique` challenges) |
| `budgets` | none | | Per-instance limits that raise `W-BUDGET`: `memory` (`256m`), `cpu` (cores), `image_size` (`1g`), `startup` (seconds) |
| `deploy_engine` | `galvanize` | | `galvanize`: deploy with the real Galvanize (its parser, playbooks and connection info, behind Traefik). `emulated`: render the compose project in Python, without Galvanize or Traefik |
| `galvanize_version` | `0.7.4` | | Galvanize image tag to deploy with: pin the version the event runs |
| `galvanize_image` | `ghcr.io/28pollux28/galvanize` | | Galvanize image (e.g. a fork) |
| `traefik_image` | `traefik:v3.7` | | Traefik image in front of the instances |
| `scheduled_rerun_days` | `7` | | Scheduled runs re-check every challenge once every this many days; `0` or `null` turns them off |
| `overrides` | none | per challenge | Settings for some challenges only, see below |

### Per-challenge overrides

`overrides` maps challenge directories (relative to the repository root, globs
allowed) to settings for those challenges only. When several patterns match,
they are applied in file order and later ones win.

| Setting | Meaning |
|---|---|
| `timeouts` | `build` / `startup` / `solve` seconds for these challenges |
| `solve_attempts` | Attempts for these challenges' solvers |
| `skip` | Stages not run: any of `build`, `deploy`, `isolation` (the second instance), `restart`, `solve`. Validation always runs |
| `allow` | Error codes accepted for these challenges: they are reported as warnings and no longer fail CI (e.g. `[E-COMPOSE-DANGEROUS]` for a jail that needs extra privileges). Use sparingly, and say why in a comment |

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

**Enforce the event's flag format.** There is no default: without `flag_format`,
flags are not checked against any format, and hints show `flag{...}` as the
example. Each event sets its own regex (hints then use its prefix):

```yaml
flag_format: '^24hCTF\{[A-Za-z0-9_!?-]+\}$'
```

A warning instead of an error during a migration:

```yaml
flag_format: '^polycyber\{.+\}$'
flag_format_level: warning
```

**Requirements on challenges that only exist in CTFd:**

```yaml
external_requirements: [Rules]
```

**Every challenge requires the Rules challenge** (players solve it first; the Rules challenge itself is
exempt). Rules can be a challenge of the repository, or only exist in CTFd (then list it in
`external_requirements` too):

```yaml
required_requirements: [Rules]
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

**Change or drop the required CFSS tag** (`required_tags` replaces the default):

```yaml
required_tags:
  - name: CFSS score
    pattern: '^CFSS:\d+(\.\d+)?/TS:[A-Z]/E:[A-Z]/HSFC:[YN]=\d+-\d+$'
    example: CFSS:0.3/TS:I/E:M/HSFC:N=4-7
    prefix: CFSS                 # a tag starting with this but malformed gets a precise message
  - name: difficulty
    pattern: '^(facile|moyen|dur)$'
    example: moyen
```

```yaml
required_tags: null              # no tag requirement
```

**Template markers of your own** (`placeholders` replaces the default list, so
repeat the ones you keep):

```yaml
placeholders: [Nom du défi, Auteur·e, ch4nge-m3, FIXME, lorem ipsum, changeme, "TODO: description"]
```

**Capacity planning:** every runtime check reports the idle footprint of one
instance (RAM, CPU, image size, time to be ready). With the team count, the run
summary projects it for the whole event, and budgets flag heavy challenges:

```yaml
expected_teams: 63
budgets:
  memory: 256m
  cpu: 0.5
  image_size: 1g
  startup: 60
```

**Accept a risk on purpose** (the error becomes a warning for this challenge only):

```yaml
overrides:
  challenges/pwn/jail:
    allow: [E-COMPOSE-DANGEROUS]   # nsjail needs SYS_ADMIN; reviewed by <name> on <date>
```

**Deploy with the Galvanize version the event runs** (bump it together with the event's
instancer; a new version can change what passes):

```yaml
galvanize_version: 0.7.4
```

A one-off test of another version, without changing the file: run the workflow with the
`galvanize-version` input, or locally `CHALLENGE_CI_GALVANIZE_VERSION=0.7.5 challenge-ci test <dir>`.

**Periodic full re-check** (catches base images that changed upstream and dead links before the
event). The caller workflow triggers daily; challenge-ci runs every N days:

```yaml
scheduled_rerun_days: 3     # 0 or null: never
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
  challenges/web/stateful-shared:      # intentionally one instance for everyone, but not marked unique
    skip: [isolation]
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
| `lfs` | `false` | Fetch Git LFS files in the build, deploy and solve jobs (validation reads the pointer files) |
| `repo-path` | `.` | Challenge repository directory inside the checkout |
| `tool-path` | none | Install challenge-ci from this directory of the checkout instead of `ci-repository@ci-ref` (self-test, `act`) |
| `solver-image` | from the ci repository owner | Default solver image (a repository's `solver_image` wins) |
| `galvanize-version` | the repository's `galvanize_version` | Galvanize version for this run |
| `build-cache` | `true` | Cache challenge image builds in the GitHub Actions cache |

## Environment variables

For local runs and special setups:

| Variable | Meaning |
|---|---|
| `CHALLENGE_CI_SOLVER_IMAGE` | Default solver image when the repository sets no `solver_image` |
| `CHALLENGE_CI_HELPER_IMAGE` | Image used to probe ports (default `python:3.12-alpine`) |
| `CHALLENGE_CI_DOCS` | Base URL of the docs linked from messages |
| `CHALLENGE_CI_REPORT` | Also write every diagnostic as JSON to this file (same as `--report`) |
| `CHALLENGE_CI_GALVANIZE_VERSION` | Galvanize version, over `galvanize_version` |
| `CHALLENGE_CI_DEPLOY_ENGINE` | `galvanize` or `emulated`, over `deploy_engine` |
| `CHALLENGE_CI_BUILD_CACHE` | `gha` (GitHub Actions cache) or `local:<dir>`: BuildKit cache for challenge images |
| `CHALLENGE_CI_BUILDER` | buildx builder for cached builds (one with the `docker-container` driver) |
| `CHALLENGE_CI_NETWORK_RETRIES` | Retries of network/registry failures (default 2) |
| `CHALLENGE_CI_DOCKER_SOCKET` | Docker socket path as seen by the Docker host, mounted into Galvanize and Traefik (default `/var/run/docker.sock`) |
| `CHALLENGE_CI_IDLE_SECONDS` | How long an instance idles before its footprint is measured (default 10) |
| `CHALLENGE_CI_ROUTE_GRACE` | Seconds a website may still get Traefik's own 404/502/504 after it starts, while Traefik registers its route, before `E-ROUTING` (default 30) |
| `NO_COLOR` | No colours in terminal output |
