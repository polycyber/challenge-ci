# Repository configuration: `.challenge-ci.yml`

Optional file at the root of a challenge repository. It holds everything that
differs between events, so the pipeline itself hard-codes nothing about the
challenges. Unknown keys are rejected (`E-CONFIG`).
[`examples/.challenge-ci.yml`](../examples/.challenge-ci.yml) is a complete example.

| Key | Default | Meaning |
|---|---|---|
| `challenges_root` | `.` | Directory searched (recursively) for `challenge.yml` / `challenge.yaml` |
| `ignore` | `.git`, `.github`, any `example` directory | Extra glob patterns (relative to the repository root) that are not challenges |
| `flag_format` | none | Regex every static flag must match, case-insensitive (`'^polycyber\{.+\}$'`) |
| `flag_format_level` | `error` | `error` or `warning` |
| `categories` | AI, Cryptography, Forensic, Misc, Network, OSINT, Programming, Pwn, Radiofrequency, Reverse, Stegano, Video Games, Web | Accepted `category` values, exact spelling and case. `null` turns the check off |
| `allowed_types` | `standard`, `dynamic`, `zync` | Allowed `type` values |
| `playbooks` | `tcp`, `http`, `custom_compose` | Allowed `playbook_name` values (CI can only deploy these three) |
| `external_requirements` | none | Challenge names that may appear in `requirements` without being in the repository (e.g. a "Rules" challenge made by hand in CTFd) |
| `required_files` | none | Files each challenge directory must contain; globs allowed, `a\|b` means either |
| `solution_dirs` | `solution`, `solutions`, `writeup`, `solve` | Directories whose files must never be listed in `files:` |
| `require_solver` | `off` | `off`, `warning` or `error` when a challenge has no [solver](solver-spec.md) |
| `default_resource_limits` | none | `cpus`, `memory`, `pids_limit` applied to every deployment, like Galvanize's `instancer.resource_limits` |
| `traefik_network` | none | Name of the production Traefik network (not reported as an unknown external network) |
| `timeouts` | `build: 1200`, `startup: 90`, `solve: 300` | Seconds |
| `solve_attempts` | `1` | Attempts before a solver failure counts (for slightly flaky solvers) |
| `mask_flags` | `true` | Hide the flags of the challenge in the GitHub logs |
| `solver_image` | `ghcr.io/polycyber/challenge-ci-solver:1` | Default solver image |
| `overrides` | none | Per-challenge settings keyed by directory (globs ok): `timeouts`, `solve_attempts`, `skip: [build, deploy, solve]` |

## Workflow inputs

The caller workflow (see [`examples/challenges.yml`](../examples/challenges.yml)) can pass:

| Input | Default | Meaning |
|---|---|---|
| `challenges` | changed ones | Comma-separated directories or names, or `all` |
| `ci-ref` | `v1` | challenge-ci version to run; keep it equal to the `@ref` in `uses:` |
| `max-parallel` | `6` | Challenges tested at once |
| `runs-on` | `ubuntu-latest` | Runner label |
| `lfs` | `false` | Fetch Git LFS files |
| `repo-path` | `.` | Challenge repository directory inside the checkout |
| `tool-path` | none | Install challenge-ci from this directory of the checkout instead of `ci-repository@ci-ref` (self-test, `act`) |
| `solver-image` | from the ci repository owner | Default solver image |
