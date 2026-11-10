# Error reference

Every message from challenge-ci has a code. `E-` codes are errors (the check
fails), `W-` codes are warnings and `N-` codes are notes (both informational).
On a pull request, they appear inline in the *Files changed* tab and in the
summary of the run. Locally, `challenge-ci validate` / `challenge-ci test`
print the same messages.

## YAML and file layout

### E-YAML-SYNTAX
`challenge.yml` is not valid YAML. The message gives the line and column, and the hint the usual cause:
a value starting with `!` `&` `*` `@` `` ` `` (quote it), a `: ` inside an unquoted value (quote it or use
`description: |-`), `[polycyber{x}]` (inside `[ ]`, braces must be quoted; prefer a `- item` list), or a tab
used for indentation.

### E-YAML-ROOT
The file is not a `key: value` mapping (empty, or a list). Start from the repository's example `challenge.yml`.

### E-YAML-DUPLICATE-KEY
The same key appears twice. YAML silently keeps the last one, so the first is lost. Merge them.

### E-CHALLENGE-FILE-NAME
A file such as `Challenge.yml` or `challenge.yml.txt` was found in a directory without a `challenge.yml`.
Only `challenge.yml` (or `challenge.yaml`), in lower case, is picked up by CTFd tooling and Galvanize.

### W-NO-CHALLENGE-YML
A changed file is not inside any challenge directory. Usually a new challenge whose `challenge.yml` is
missing or misnamed. Ignore it for files that are not challenges, or list them in `ignore`.

### E-NOT-A-CHALLENGE
A path given on the command line holds no `challenge.yml`.

### E-NO-BASE
`challenge-ci test` without a path checks the challenges your branch changed, compared with the main
repository. It found no `upstream/main` or `origin/main` to compare with (or the `--base` you gave does not
exist). Add the main repository as a remote (`git remote add upstream <url> && git fetch upstream`), pass
`--base <branch>`, or name the challenge directories to check.

### E-CONFIG
`.challenge-ci.yml` is invalid. See [configuration.md](configuration.md).

## ctfcli fields

### E-UNKNOWN-KEY
A top-level key that is neither in the ctfcli spec nor `playbook_name` / `deploy_parameters`. Usually a
typo (`file` instead of `files`, which would make CTFd ship no file). Plugin fields go under `extra:`;
dynamic scoring goes under `extra:` too.

### E-MISSING-FIELD
A required field (`name`, `author`, `category`, `description`, `type`, `value`) is missing or empty.

### E-TYPE
A field has the wrong kind of value. Common cases: `value: "100"` (quoted number: remove the quotes),
`unique: "false"` (Galvanize treats any string as false: write `false`), `name: yes` (YAML reads it as a
boolean: quote it).

### E-ENUM
A field only accepts a fixed set of values (`logic`, `state`, `solution.state`).

### E-TYPE-UNKNOWN
`type` is not allowed. Use `zync` for challenges with a deployed instance, `standard` (or `dynamic`) otherwise.
The repository can allow more types with `allowed_types`.

### E-CATEGORY
`category` is not exactly one of the accepted categories: challenge-ci's default list (AI, Cryptography,
Forensic, Misc, Network, OSINT, Programming, Pwn, Radiofrequency, Reverse, Stegano, Video Games, Web) or the
repository's own `categories` in `.challenge-ci.yml`, plus its `extra_categories` (see the
[recipes](configuration.md#recipes)). The message lists the accepted ones; use one of them with the same spelling and case. This keeps `steg` / `Stegano` /
`Steganography` from splitting one category into several on the scoreboard.

### E-NAME-WHITESPACE
The name has leading/trailing spaces. Requirements and CTFd lookups compare names exactly.

### E-DUPLICATE-NAME
Two challenges have the same `name`. CTFd and the deploy tooling look challenges up by name, so one would
overwrite the other.

### E-DYNAMIC-SCORING
A `dynamic` challenge needs `extra.initial`, `extra.decay` and `extra.minimum` (whole numbers, minimum ≤ initial).

### E-NO-FLAG
No flags: nobody could ever solve the challenge.

### E-FLAG
A flag entry is malformed: unknown keys, a `type` other than `static`/`regex`, a `data` other than
`case_sensitive`/`case_insensitive`, an empty content, or a regex that does not compile.

### E-FLAG-WHITESPACE
The flag starts or ends with a space or newline (often from a quoted `" polycyber{...}"` or a `|` block).
Players would have to type it.

### E-FLAG-FORMAT
A static flag does not match the event's flag format (`flag_format` in `.challenge-ci.yml`).

<a id="e-file"></a><a id="e-file-missing"></a><a id="e-file-outside"></a><a id="e-file-dir"></a>
### E-FILE / E-FILE-MISSING / E-FILE-OUTSIDE / E-FILE-DIR
An entry of `files:` (or `solution:`) is not a path, does not exist, points outside the challenge directory,
or is a directory. Paths are relative to `challenge.yml` and case-sensitive. When the file exists under
another path or is excluded by a `.gitignore` rule, the hint says so.

### E-FILE-SOLUTION
A file listed in `files:` is inside a solution directory: it would be handed to players.

### W-FILE-LARGE
A handout is over 100 MB.

### E-HINT
A hint is malformed: unknown keys, no content, a negative cost, or `requirements` naming a hint `key` that
does not exist.

### E-REQUIREMENTS
`requirements` is neither a list of names nor `{prerequisites: [...], anonymize: bool}`.

### E-REQUIREMENT-UNKNOWN
A requirement is not the `name` of any challenge in the repository. Check the exact spelling (case
included). A challenge that only exists in CTFd goes into `external_requirements`.

<a id="e-requirement-self"></a><a id="e-requirement-cycle"></a>
### E-REQUIREMENT-SELF / E-REQUIREMENT-CYCLE
The challenge requires itself, or requirements loop (A needs B needs A): none of them could be unlocked.

### W-REQUIREMENT-ID
A requirement is a numeric CTFd ID, which differs between CTFd instances. Use the name.

### E-NEXT-UNKNOWN
`next` names a challenge that does not exist.

### E-SCHEDULED-AT
`scheduled_at` must be an ISO 8601 date with a timezone, e.g. `"2026-06-15T14:00:00-04:00"`.

### W-CTFCLI-DEPLOY-FIELD
Top-level `image` / `protocol` / `host` are ctfcli's own deployment settings; Galvanize ignores them. Use
`deploy_parameters`.

### E-REQUIRED-FILE
A file the repository requires in every challenge (`required_files`) is missing, e.g. `README.md` or
`solution/README.md`.

### E-SOLVER-REQUIRED
The repository requires a solver (`require_solver`) and none was found. See the [solver spec](solver-spec.md).

### E-SOLVER-MISSING
`healthcheck:` points to a file that does not exist.

## Galvanize fields (`type: zync`)

### W-DEPLOY-IGNORED
`deploy_parameters` / `playbook_name` on a challenge that is not `type: zync`: they are ignored, and no
instance will be deployed. Set `type: zync` or remove them.

### E-DEPLOY-MISSING
A `zync` challenge without `deploy_parameters` (and no compose file).

### E-UNKNOWN-DEPLOY-KEY
A `deploy_parameters` (or `resource_limits`) key Galvanize does not know. Usually a typo
(`publish_ports`, `httpport`, `image_name`).

<a id="e-playbook-missing"></a><a id="e-playbook"></a>
### E-PLAYBOOK-MISSING / E-PLAYBOOK
No `playbook_name` (and no compose file to default to `custom_compose`), or one that is not
`tcp` / `http` / `custom_compose`.

### E-IMAGE-MISSING
The `tcp` and `http` playbooks need `deploy_parameters.image`: the tag the challenge's Dockerfile is built with.

### E-IMAGE-NAME
`deploy_parameters.image`, or a compose service's `image:`, is not a valid Docker image reference, so the
deploy tooling's `docker build -t` would refuse it. Checked with Docker's own grammar: a lower-case repository
path (letters, digits, and `.` `_` `__` `-` between them, parts separated by `/`), an optional registry host
(the only part that may have capitals, e.g. `Registry.example.com:5000/`), an optional `:tag` (up to 128
letters, digits, `_` `.` `-`, not starting with `.` or `-`), at most 255 characters. The message gives the exact
reason. A digest (`@sha256:...`) is refused on images the challenge builds, because a build tag cannot have one.

### N-COMPOSE-BUILD-ONLY
The challenge has a compose file but uses the `tcp` or `http` playbook: the compose file is only used to
build the image. Its ports, volumes and extra services do not exist during the event.

<a id="e-ports-missing"></a><a id="e-ports"></a>
### E-PORTS-MISSING / E-PORTS
The `tcp` playbook needs `published_ports`, a list of `1337`, `"53/udp"` or `"22/ssh"` entries. Without
it the deployment fails during the event.

<a id="e-ports-fixed-host"></a><a id="w-ports-fixed-host"></a>
### E-PORTS-FIXED-HOST / W-PORTS-FIXED-HOST
A fixed host port (`"8000:80"`): the second team's instance cannot start because the port is taken. Give
only the container port; Galvanize picks a free host port. A warning only with `unique: true`.

### E-ENV-IGNORED
`deploy_parameters.env` on a `custom_compose` challenge. Galvanize's custom_compose playbook never reads
it, so the containers run without those variables. A FLAG set there silently differs from the deployed one.
Put the variables under the service's `environment:` in the compose definition.

### W-PORTS-IGNORED
A field the chosen playbook ignores (e.g. `published_ports` with `http`).

### E-COMPOSE-INLINE-TYPE
`compose_definition` is written as a YAML mapping, but Galvanize only accepts a string: it ignores the
mapping (and uses the compose file instead, if there is one). Delete it and keep the compose file, or write
`compose_definition: |`.

<a id="e-compose-file"></a><a id="e-compose-missing"></a><a id="e-compose-invalid"></a>
### E-COMPOSE-FILE / E-COMPOSE-MISSING / E-COMPOSE-INVALID
`compose_file` does not exist; `custom_compose` without any compose definition; or the compose file is not
valid YAML / has no `services`.

### E-EXPOSE
The `expose` block is malformed or names a service that is not in the compose file.

### W-NO-EXPOSE
A compose challenge without `expose`: Galvanize routes no service to players.

<a id="w-compose-no-image"></a><a id="e-compose-no-image"></a>
### W-COMPOSE-NO-IMAGE / E-COMPOSE-NO-IMAGE
A service with `build:` but no `image:` relies on the deploy tooling's automatic tag; one with neither cannot
run. Add `image: <name>` next to `build:`.

### E-COMPOSE-CONTAINER-NAME
`container_name` makes every deployment after the first fail (names are global on the Docker host).

### E-COMPOSE-BIND-MOUNT
A bind mount of challenge files (`./data:/data`). Galvanize deploys only the compose text, so the files are
not on the event's Docker host. `COPY` them into the image.

### W-COMPOSE-TRAEFIK-LABELS
Hand-written Traefik labels with a fixed `Host()`: all instances would share one hostname. Use `expose`
with `type: http`.

### W-COMPOSE-EXTERNAL-NETWORK
An external network must already exist on the event's Docker host. Galvanize connects exposed services
to Traefik by itself.

## Build

### E-BUILD-FAILED
`docker build` or `docker compose build` failed. The message points to the failing Dockerfile line when
possible, the hint names the likely cause (missing `COPY` source, unknown base image, package not found,
wrong architecture), and the job log holds the full build output.

### E-BUILD-TIMEOUT
The build took longer than `timeouts.build`.

### W-DOCKERFILE-UNUSED
A compose challenge has a Dockerfile that no service builds.

### E-IMAGE-NOT-BUILT
The deployment needs an image that the challenge does not build and that cannot be pulled. Typically
`deploy_parameters.image` (or a compose `image:`) points to a registry path (`ghcr.io/...`) while the
Dockerfile is built under another tag. Make the names match: the deploy tooling builds images on the event
host and never pulls from a private registry.

### N-IMAGE-PULLED
The deployment uses a public image that is not built from the challenge (e.g. `redis:7`). Fine when intended.

## Deployment

<a id="e-deploy-config"></a><a id="e-deploy-failed"></a>
### E-DEPLOY-CONFIG / E-DEPLOY-FAILED
The compose project could not be generated, or `docker compose up` failed. The rendered compose file is in
the log; run it locally with `docker compose -f <file> up` to reproduce.

### E-CONTAINER-START
A container could not start at all: usually the `CMD`/`ENTRYPOINT` program does not exist, is not
executable, has Windows line endings, or targets another CPU architecture.

### E-CONTAINER-EXITED
A container stopped or keeps restarting. A challenge service must run in the foreground: no `&`, no daemon
mode. The service's last log lines are included.

### E-CONTAINER-OOM
A container was killed for exceeding its memory limit (the production limit, see
`default_resource_limits` / `resource_limits`).

### E-CONTAINER-UNHEALTHY
A container's own healthcheck fails. Its last output is included.

### E-STARTUP-TIMEOUT
Containers were not running (or healthy) after `timeouts.startup` seconds.

### W-NO-ENDPOINT
Nothing is declared for players to connect to, so ports could not be checked and the solver gets no target.

### E-ENDPOINT-SERVICE
An endpoint refers to a service that has no container.

## Ports

### E-PORT-LOOPBACK
The service listens on `127.0.0.1` (or `::1`): it only accepts connections from inside its own container, so
players cannot reach it. Bind to `0.0.0.0`: `app.run(host="0.0.0.0")`, `--bind 0.0.0.0`,
`socat TCP-LISTEN:1337,fork,reuseaddr EXEC:./chall`, etc.

### E-PORT-NOT-LISTENING
Nothing listens on the declared port. The message lists the ports the service does listen on: fix
`published_ports` / `http_port` / `expose`, or the server's port.

### E-PORT-UNREACHABLE
The port listens but connections from another container fail.

### E-HTTP-NOT-HTTP
An endpoint declared as HTTP (`http` playbook, or `expose` with `type: http`) does not answer HTTP. Use the
`tcp` playbook for raw TCP services, or fix the port.

### W-PORT-PROBE
CI could not inspect the container's sockets (helper image unavailable); the port checks were skipped.

### N-PORT-UNDECLARED
The service also listens on ports that are not declared. Fine for internal ports.

### N-EXPOSE-MISMATCH
The image's `EXPOSE` differs from the ports in `challenge.yml`. Keep them in sync so reviewers see the real port.

## Solver

See the [solver spec](solver-spec.md).

### E-SOLVER-FAILED
The solver exited with a non-zero code. The hint covers the usual causes: a missing Python module (add a
`requirements.txt` next to the solver), a hard-coded `localhost`/IP (read `CHALLENGE_HOST`/`CHALLENGE_PORT`/
`CHALLENGE_URL`, or take `HOST PORT` arguments), a missing file, or an argument CI does not pass (CI calls
`solve.py HOST PORT` for instanced challenges, `solve.py` otherwise).

### E-SOLVER-WRONG-FLAG
The solver succeeded but stdout contains none of the flags in `challenge.yml`. The message says whether it
printed nothing, nothing flag-like, or a flag that differs from the nearest expected one (by case, length,
or which positions), without revealing the flag. Usually the flag in `challenge.yml` and the one in the
deployed challenge (Dockerfile `ENV`, compose `environment`, `flag.txt`) disagree.

### E-SOLVER-TIMEOUT
The solver ran longer than `timeouts.solve`. Make sure it exits (no `interactive()`, close sockets).

<a id="e-solver-start"></a><a id="e-solver-image"></a>
### E-SOLVER-START / E-SOLVER-IMAGE
The solver container could not be created, or its custom `Dockerfile` does not build.

## Environment

### E-DOCKER
Docker (or Docker Compose v2) is not available, so only static checks ran.

### E-INTERNAL
challenge-ci itself crashed. This is a bug in the pipeline: report it with a link to the run.
