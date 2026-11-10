# challenge-ci

CI for CTF challenge repositories. For every challenge a push or pull request
touches, it:

1. **validates `challenge.yml`** against the [ctfcli spec](https://github.com/CTFd/ctfcli/blob/master/ctfcli/spec/challenge-example.yml)
   and the [Galvanize](https://github.com/28Pollux28/galvanize) fields
   (`type: zync`, `playbook_name`, `deploy_parameters`), plus repository-wide
   rules: unique names and flags, existing requirements, flag format,
   categories, the CFSS tag, leftover template text, CTFd's size limits, the
   flags the deployment actually sets, dangerous container settings,
   unpinned base images and broken entrypoint scripts;
2. **builds the Docker image(s)** of instanced challenges the way the deploy
   tooling does;
3. **deploys them with the real Galvanize** (pinned version, its own parser,
   playbooks and connection info, behind Traefik) as a player starts an
   instance, and **checks the ports**: every declared port must be
   open on all interfaces and reachable, HTTP endpoints must speak HTTP.
   It then starts **a second instance next to the first** (as for a second
   team), **restarts** the containers, and reports each instance's **idle
   footprint** (RAM, CPU, image size, time to be ready), projected for the
   event's team count;
4. **runs the solver**, if the challenge has one, against that deployment
   and checks it prints a flag from `challenge.yml`
   ([solver spec](docs/solver-spec.md)).

Every problem comes with a code, the file and line it is about, and how to fix
it. On pull requests, the problems show up inline in *Files changed*.
See the [error reference](docs/errors.md).

```
ERROR E-PORT-LOOPBACK [web/notes] web/notes/challenge.yml:10
      service 'web' listens on 127.0.0.1:5000, which only accepts connections from inside its own container
      fix: Bind to 0.0.0.0 (all interfaces) instead of 127.0.0.1/localhost, e.g. app.run(host="0.0.0.0") ...
```

Nothing in the pipeline is specific to a challenge or an event: per-repository
settings (flag format, categories, production resource limits, timeouts...)
live in an optional [`.challenge-ci.yml`](docs/configuration.md) in each
challenge repository; [its recipes](docs/configuration.md#recipes) cover the
common changes, such as adding a category to the default list.

## Using it in a challenge repository

1. Copy [`examples/challenges.yml`](examples/challenges.yml) to
   `.github/workflows/challenges.yml`. It calls this repository's reusable
   workflow at `@v1`, so pipeline updates need no change in the challenge
   repositories.
2. Optionally add a `.challenge-ci.yml` (start from
   [`examples/.challenge-ci.yml`](examples/.challenge-ci.yml)).
3. In the repository settings:
   * **Branch protection** on `main`: require the status check
     `challenge-ci / challenge-ci result`. It is a single job that is green only when
     validation and every challenge job passed, so its name never changes.
   * **Private repositories:** allow workflows on pull requests from forks
     (Settings → Actions → General → *Fork pull request workflows*), or fork
     pull requests run nothing. The organization setting must allow it too.
   * Consider *Require approval for first-time contributors* (the default
     on public repositories): fork pull requests build and run code from
     their author.
   * Add a `CODEOWNERS` entry for `.github/` so changes to the workflow
     in a pull request need a maintainer's review.
4. Tell authors (in `CONTRIBUTING.md`) to enable Actions once in their fork
   (*Actions* tab → *I understand my workflows, enable them*). Pushes to
   their fork are then checked before they open the pull request.

### When it runs

| Event | Where | What is checked |
|---|---|---|
| `pull_request` | main repository (from forks or branches) | challenges the PR changes |
| `push` | forks only | challenges the push changes (new branch: compared with where it left `main`) |
| `workflow_dispatch` | anywhere | `all` (default) or the listed challenges |
| any change to `.challenge-ci.yml` | | every challenge (validation) |

Validation of a changed challenge includes the checks that span the whole
repository (duplicate names, requirements). Challenges with validation errors
skip the Docker stages; the others still run. Each runtime check is a separate
job named after the challenge directory, with its own log.

Fork pull requests run with a read-only token and no secrets, which is all the
pipeline needs (no image is pushed anywhere).

## Check your challenge before pushing

Authors run exactly what CI runs, on their own machine, before pushing to
their fork. Two ways to get it; both need Docker running.

**With Python 3.10+** (pipx keeps it isolated):

```sh
pipx install /path/to/challenge-ci        # a clone of this repository
# once published: pipx install git+https://github.com/polycyber/challenge-ci@v1
```

**With Docker only** (Linux, macOS, Windows/WSL): the wrapper builds a small
image from a clone of this repository on first use and drives your Docker
engine through its socket.

```sh
/path/to/challenge-ci/scripts/challenge-ci-docker test
```

Without the wrapper (e.g. PowerShell), build the image once with
`docker build -t challenge-ci:local /path/to/challenge-ci`, then from the root of
the challenge repository run
`docker run --rm -it -v /var/run/docker.sock:/var/run/docker.sock -v "${PWD}:${PWD}" -w "${PWD}" challenge-ci:local test`.

Then, from anywhere in your clone of the challenge repository:

```sh
challenge-ci test                            # the challenges your branch changed, uncommitted work included
challenge-ci test challenges/web/notes       # a given challenge
challenge-ci test challenges/web/notes --keep          # leave it running to poke at it
challenge-ci test challenges/web/notes --stages build  # only some stages: build,deploy,solve
challenge-ci validate                        # static checks of every challenge, no Docker
challenge-ci validate --changed              # static checks of what you changed
```

**Before every commit or push**, automatically:

```sh
challenge-ci install-hook             # validate --changed before each commit
challenge-ci install-hook --pre-push  # full test (Docker) before each push
```

or, with [pre-commit](https://pre-commit.com), the `challenge-ci-validate` and `challenge-ci-test`
hooks of this repository (see [`.pre-commit-hooks.yaml`](.pre-commit-hooks.yaml)).

"What your branch changed" is computed like CI does on a pull request: every
file changed since your branch left `upstream/main` (the main repository, as set
up in CONTRIBUTING), or `origin/main` when there is no `upstream` remote, plus
staged, unstaged and untracked files. Use `--base <branch>` to compare with
something else. The run ends with a table of each challenge's stages and the
same messages CI would show.

## Documentation

* [challenge.yml format](docs/challenge-format.md): fields, playbooks, how CI builds and deploys
* [Solver specification](docs/solver-spec.md)
* [Configuration and customisation](docs/configuration.md): `.challenge-ci.yml` settings (which extend or replace
  their defaults), per-challenge overrides, recipes (add or replace categories, other challenge types, flag
  format, production limits, slow or skipped challenges), workflow inputs
* [Error reference](docs/errors.md)

## Developing challenge-ci

```sh
pip install -e '.[test]'
python -m pytest            # Docker tests are skipped when Docker is not running
```

`tests/fixtures/repo` holds challenges that must pass (one per playbook, plus
an offline one) and `tests/fixtures/broken` challenges that must fail with the
codes listed in its `expected.yml`. Adding a check means adding its code to
[docs/errors.md](docs/errors.md) (a test enforces it) and a fixture.

The Galvanize behaviour is mirrored in [`challenge_ci/galvanize.py`](challenge_ci/galvanize.py);
update it when Galvanize changes how it reads `challenge.yml` or deploys.

### Releases

Challenge repositories follow the moving major tag `v1`. To release:
1. move the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md) under the new version;
2. bump `__version__` in `challenge_ci/__init__.py`;
3. tag `vX.Y.Z`, then move `v1` (`git tag -f v1 && git push -f origin v1`).

Dependabot keeps actions (pinned to commit SHAs), Python libraries and base images current. The
default Galvanize version (`galvanize_version` in `challenge_ci/config.py`) and the Traefik image
are bumped by hand after a full self-test: a new Galvanize can change what passes, so a version
that makes existing challenges fail goes to a new major version. The `solver-image` workflow
publishes `ghcr.io/polycyber/challenge-ci-solver:1`. Breaking changes (a new
check that fails existing challenges, a changed solver contract) go to `v2`.
Challenge repositories then opt in by changing `@v1` and `ci-ref`.
