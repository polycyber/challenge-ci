# Error reference

Every message from challenge-ci has a code. `E-` codes are errors (the check
fails), `W-` codes are warnings and `N-` codes are notes (both informational).
On a pull request, they appear inline in the *Files changed* tab and in the
summary of the run. Locally, `challenge-ci validate` / `challenge-ci test`
print the same messages.

## Errors, warnings and notes

| Prefix | Level | Effect |
|---|---|---|
| `E-` | error | **The check fails**: `challenge-ci` exits with code 1 and the required `challenge-ci result` job is red, so the pull request shows a failed check. For that challenge, the later stages are skipped: a validation error skips build, deploy and solve; a build error skips deploy and solve; a deploy error (ports, second instance, restart included) skips solve. Other challenges are still checked, each in its own job. |
| `W-` | warning | Reported (annotation on the pull request, job summary, terminal) but **the pipeline continues and can pass**. Something to look at, often legitimate. |
| `N-` | note | Information only; never affects the result. |

A few levels can be changed:

* `E-FLAG-FORMAT` follows `flag_format_level` (`error` or `warning`), and only runs when the repository sets
  `flag_format`.
* `E-SOLVER-REQUIRED` follows `require_solver` (`off`, `warning` or `error`).
* A fixed host port is `E-PORTS-FIXED-HOST`, or `W-PORTS-FIXED-HOST` on a `unique: true` challenge.
* `overrides.<challenge dir>.allow: [E-...]` turns the listed errors into warnings for that challenge only,
  when a maintainer accepts the risk (see [configuration](configuration.md#per-challenge-overrides)).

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
`unique: "false"` or `show_tcp_ports: "true"` (Galvanize treats any string as false: write `false` / `true`), an empty `instance_group`, `name: yes` (YAML reads it as a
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

### E-REQUIREMENT-MISSING
The repository requires every challenge to list some challenges in `requirements` (`required_requirements` in
`.challenge-ci.yml`, e.g. a Rules challenge players solve first), and this one does not. Add them:
`requirements: [Rules]`. The object form `{prerequisites: [...]}` works too.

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

### E-PLACEHOLDER
A text field (name, author, category, description, flags, tags, hints...) still contains text from the example
challenge, such as `Nom du défi`, `Auteur·e` or `POLYCYBER{ch4nge-m3}`. The markers are `placeholders` in
`.challenge-ci.yml` (default: the PolyPwn templates plus `FIXME`, `lorem ipsum`, `changeme`).

### E-CTFD-LIMIT
A value is longer than CTFd can store: name, category, type, tags and hint titles are limited to 80 characters,
topics to 255. CTFd would refuse the challenge at import.

<a id="e-tag-required"></a><a id="e-tag-malformed"></a>
### E-TAG-REQUIRED / E-TAG-MALFORMED
A tag the repository requires is missing, or a tag that looks like it (same prefix) does not have the expected
form. By default every challenge needs a CFSS score tag such as `CFSS:0.3/TS:I/E:M/HSFC:N=4-7`
(`required_tags` in `.challenge-ci.yml`).

### W-RELATIVE-LINK
The description or a hint links to a relative path (`![map](img/map.png)`). CTFd shows the text on its own
pages, so the link breaks. Use an absolute URL, a file uploaded through `files:`, or a ctfcli `{media/...}`
placeholder.

### W-HINT-COST
A hint costs more points than the challenge is worth, so buying it is never useful.

### E-FLAG-DUPLICATE
Another challenge has the same static flag. Solving one would solve both; usually a copy-paste.

### E-FLAG-MISMATCH
What is deployed sets a flag that is not in `challenge.yml`. The places checked are the ones that end up in the
running instance: `deploy_parameters.env` (tcp/http), the deployed compose services' `environment:`
(custom_compose), `ENV`/`ARG` in the Dockerfiles that are built (unless the deployment overrides that
variable). Handout files are not checked, so a fake flag given to players for local testing is fine.

### W-FLAG-FILE-MISMATCH
A file named `flag`/`flag.txt` that a Dockerfile copies into the image holds a flag-shaped value that is not in
`challenge.yml`. Only a warning: it may be a decoy on purpose. Files whose content does not look like a flag
(e.g. "Good try!") are ignored. The real flag is never printed; the message
says how the two differ.

### W-SOLUTION-FLAG
The writeup (`solution/README.md`, `solution.md`...) gives a flag, and it is not one of the flags in
`challenge.yml`. Writeups are published after the event.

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
(`publish_ports`, `httpport`, `image_name`), or a key newer than the repository's `galvanize_version`
(`show_tcp_ports` and `instance_group` need 0.7.5).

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

### W-TCP-HIDDEN
The challenge exposes a website (`type: http`) and tcp endpoints, without `show_tcp_ports: true`. Galvanize's
connection info then lists only the websites: players never learn the tcp ports. Add `show_tcp_ports: true` to
`deploy_parameters` (Galvanize 0.7.5 or later: older versions cannot list them), so the published tcp ports are
listed after the websites.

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

### E-COMPOSE-DANGEROUS
A compose service gets powers over the event's Docker host, which every team's instances share: `privileged:
true`, a host namespace (`network_mode`, `pid`, `ipc`, `uts`, `userns_mode`, `cgroup: host`), `devices:`,
dangerous capabilities (`SYS_ADMIN`, `SYS_PTRACE`, `NET_ADMIN`, `SYS_MODULE`, `ALL`...), a disabled kernel
protection (`security_opt: seccomp=unconfined`, `apparmor=unconfined`...), or the Docker socket. A player with
code execution could take over the host. When a challenge truly needs it (e.g. a jail built on nsjail), a
maintainer accepts it explicitly with `overrides: {<dir>: {allow: [E-COMPOSE-DANGEROUS]}}`.

### W-COMPOSE-CAP-ADD
Other added capabilities. Fine when needed, but each one widens what an attacker can do.

### W-EXPOSE-DEFAULT-NETWORK
A service exposed with `type: http` declares no `networks:`. Galvanize (0.7.x) attaches it to the Traefik
network, and a service with an explicit network list loses Docker Compose's implicit `default` network: it can
no longer reach the other services (database, back end). Declare `networks: [default]` on it; Galvanize adds the
Traefik network next to it.

### W-COMPOSE-FIXED-NAME
A volume or network has a fixed `name:`, so every team's copy of the project shares it (state leaking between
teams, or one instance blocking the others). Remove `name:`.

### W-BASE-UNPINNED
A Dockerfile `FROM` (checked statically), or an image a compose service actually pulls (checked during the
runtime stage), has no tag or uses `:latest`. The deploy tooling
rebuilds everything on the event host before the event, so the image could differ from the one tested. Pin a
version (`python:3.12-slim`).

### E-SCRIPT-CRLF
A shell script copied into the image (or a `.sh` solver) has Windows line endings. On Linux it fails with
`bad interpreter: /bin/bash^M` or `$'\r': command not found`. Convert it to LF; a `.gitattributes` line
`*.sh text eol=lf` prevents it from coming back.

### E-SCRIPT-NOT-EXECUTABLE
The exec-form `ENTRYPOINT`/`CMD` starts a script that is not executable and the Dockerfile never `chmod`s it:
the container would fail with "permission denied". `git update-index --chmod=+x <file>`, or `RUN chmod +x`.

## Galvanize (deployment engine)

### E-GALVANIZE-SKIPPED
The real Galvanize (the version set by `galvanize_version`) refuses to index the challenge, so it would not exist
for players. The message gives Galvanize's own reason (invalid YAML for its parser, missing name/category/type,
`expose` naming a missing service, compose file not found...). Checked by the plan job for every changed
instanced challenge, and again before deploying.

### E-GALVANIZE-DEPLOY
Galvanize accepted the deployment request but its playbook failed (status `error`) or never became `running`.
The message has Galvanize's error and the job log has its Ansible output: typically an image that does not exist
on the host, a compose file Docker Compose rejects, or a port conflict.

<a id="e-galvanize-env"></a><a id="w-galvanize-unchecked"></a>
### E-GALVANIZE-ENV / W-GALVANIZE-UNCHECKED
CI could not start Galvanize or Traefik (image not found for `galvanize_version`, registry down, Docker
problem). It is not about the challenge: re-run the job. In the plan job it is only a warning, since the
runtime stage tries again.

### E-NO-CONNECTION-INFO
Galvanize deployed the challenge but gives players no connection information: no `published_ports` (tcp), or no
`expose` entry (custom_compose).

### E-PLAYER-UNREACHABLE
Connecting the way players do (to the published port on the instancer host, or through Traefik) fails although
the service listens inside its container.

### E-ROUTING
Traefik answers instead of the challenge: `404 page not found` means the service is not attached to Traefik
(for compose, list it in `expose` with `type: http`, and keep its networks), `502`/`504` means nothing listens
on the declared port (`http_port`, `expose.port`).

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

### E-ISOLATION
A second instance of the challenge, started next to the first as for a second team, fails (or breaks the first
one). Galvanize runs one copy of the project per team on the same host; look for state shared between copies:
volumes or networks with a fixed `name:` or `external: true`, host paths, locks. Set `unique: true` if a single
shared instance is intended. Not run for `unique: true` challenges; skippable with `skip: [isolation]`.

### E-RESTART
After `docker compose restart`, the challenge does not come back (crash loop, port closed). Docker restarts
crashed containers and everything after a host reboot, so startup must be repeatable: do not delete files the
service needs on its first run. Skippable with `skip: [restart]`. The solver runs after this restart.

### W-BUDGET
The instance's idle footprint (RAM, CPU, image size) or its time to become ready is over a limit set in
`budgets` (`.challenge-ci.yml`). The run always reports the footprint, and projects it for `expected_teams`
teams when set.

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
printed nothing, nothing flag-like, only the value that goes between the braces (when players must submit
`polycyber{<value found>}`, the solver must print it wrapped the same way), or a flag that differs from the
nearest expected one (by prefix, case, length, or which positions), without revealing the flag. Usually the flag in `challenge.yml` and the one in the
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
