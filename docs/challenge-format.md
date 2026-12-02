# challenge.yml format

`challenge.yml` follows the [ctfcli challenge spec](https://github.com/CTFd/ctfcli/blob/master/ctfcli/spec/challenge-example.yml),
plus two fields read by the Galvanize instancer (`playbook_name`,
`deploy_parameters`). Any other top-level key is reported as an error
(`E-UNKNOWN-KEY`), with a suggestion when it looks like a typo (`file` → `files`).
CTFd plugin fields that ctfcli does not know go under `extra:`.

## Common fields (ctfcli)

| Field | Required | Type | Checked |
|---|---|---|---|
| `name` | yes | text | unique across the repository; no surrounding spaces |
| `author` | yes | text | quote values starting with `!`, `&`, `*`, `@`, `` ` `` |
| `category` | yes | text | exactly one of the accepted categories (default: AI, Cryptography, Forensic, Misc, Network, OSINT, Programming, Pwn, Radiofrequency, Reverse, Stegano, Video Games, Web; a repository can set its own) |
| `description` | yes | text (Markdown) | not empty; use `description: \|-` for several lines |
| `type` | yes | `standard`, `dynamic`, `zync` (repository may allow others) | |
| `value` | yes (not for `dynamic`) | whole number ≥ 0 | not quoted |
| `extra` | for `dynamic` | mapping | `initial`, `decay`, `minimum` (≥ 0, minimum ≤ initial), `function`: linear/logarithmic |
| `flags` | yes | list | text, or `{type: static\|regex, content, data: case_sensitive\|case_insensitive}`; regexes compile; no surrounding spaces; static flags match `flag_format` |
| `files` | no | list of paths | exist, relative to `challenge.yml`, inside the challenge, not directories, not in a solution directory, not ignored by `.gitignore` |
| `hints` | no | list | text, or `{content, cost ≥ 0, title, key, requirements: [keys of other hints]}` |
| `requirements` | no | list of names | each is the `name` of a challenge in the repository (or in `external_requirements`), no cycles; or `{prerequisites: [...], anonymize: bool}` |
| `next` | no | name | exists |
| `tags`, `topics` | no | list of text | |
| `attempts` | no | whole number ≥ 0 | |
| `logic` | no | `any`, `all`, `team` | |
| `state` | no | `hidden`, `visible` | |
| `connection_info`, `attribution`, `module` | no | text | |
| `healthcheck` | no | path | exists; used as the [solver](solver-spec.md) |
| `solution` | no | path or `{path, state}` | exists |
| `scheduled_at` | no | ISO 8601 with timezone | |
| `image`, `protocol`, `host` | no | | ctfcli's own deployment; ignored by Galvanize (warning on `zync` challenges) |
| `version` | no | | |

## Instanced challenges (`type: zync`)

A `zync` challenge gets one instance per team (or one shared instance with
`unique: true`), deployed by Galvanize with one of three playbooks.

```yaml
type: zync
playbook_name: tcp            # tcp | http | custom_compose
deploy_parameters:
  image: my-challenge         # tag of the image built from the Dockerfile
  published_ports: [1337]     # tcp
  http_port: 8000             # http (default 80)
  unique: false               # true: a single instance shared by everyone
  instance_group: dna-lab     # optional (Galvanize 0.7.5+): challenges with the same group share one instance per team
  env:                        # environment variables of the container
    FLAG: polycyber{...}
  resource_limits:            # overrides Galvanize's defaults
    cpus: "0.5"
    memory: 256m
    pids_limit: 100
```

| Playbook | Use it for | Needs | Players get |
|---|---|---|---|
| `tcp` | a raw TCP/UDP service (`nc host port`) | `image`, `published_ports` | each port on a random host port |
| `http` | a website | `image`, `http_port` if not 80 | `https://<instance>.<domain>` through Traefik |
| `custom_compose` | several containers | a compose file next to `challenge.yml`, `expose` | the exposed services |

### `published_ports` (tcp)

A list of container ports: `1337`, `"53/udp"`, or a port with a
connection-info hint such as `"22/ssh"` (players see `ssh://host:port`).
`"8080:1337"` fixes the host port and only works with `unique: true`.

### Compose (`custom_compose`)

Galvanize picks the compose definition from, in order: an inline
`deploy_parameters.compose_definition` (**a string**, `compose_definition: |`),
`deploy_parameters.compose_file`, or the first of `compose.yaml`,
`compose.yml`, `docker-compose.yaml`, `docker-compose.yml` next to
`challenge.yml`. With a compose file and no `playbook_name`, the playbook is
`custom_compose`.

Galvanize only receives the compose **text** and runs it on the event's Docker
host. Therefore:

* every service needs an `image:`. Services with `build:` are built beforehand
  (by CI and by the deploy tooling); give them an explicit `image:` name;
* no bind mounts of challenge files (`./data:/data`): copy files into the image;
* no `container_name`, no fixed host ports, no hand-written Traefik labels:
  every team gets its own copy of the project;
* players reach a service only if it is listed in `expose`:

```yaml
deploy_parameters:
  expose:
    - service: web       # compose service name
      port: 80           # port it listens on inside the container
      type: http         # http (through Traefik) or tcp (published port)
    - service: ssh
      port: 22
      type: tcp
      scheme: ssh        # optional connection-info hint
  show_tcp_ports: true   # needed to show the ssh port: see below
```

When a challenge exposes a website (`type: http`), Galvanize's connection info lists only the websites, so
players never see its `tcp` endpoints. From Galvanize 0.7.5, add `show_tcp_ports: true` (a real boolean) to `deploy_parameters` and
the published tcp ports follow the websites, one per line. Without any http endpoint, tcp ports are always
listed. CI warns with `W-TCP-HIDDEN` when tcp endpoints would be hidden, and refuses `show_tcp_ports` /
`instance_group` when `galvanize_version` is older than 0.7.5, which ignores them.

## How CI builds and deploys

1. **Build.** If a compose file has services with `build:`, CI runs
   `docker compose build` (a service with `build:` but no `image:` is tagged
   `<directory>_<service>:latest`, like ctfd-management's `challenges.sh`).
   Otherwise the `Dockerfile` next to `challenge.yml` is built with
   `deploy_parameters.image` as its tag. Every image the deployment uses must
   then exist, either because it was just built or because it is public
   (`E-IMAGE-NOT-BUILT` otherwise).
2. **Deploy.** CI starts the real Galvanize (`galvanize_version`, default 0.7.4) with a Traefik in front,
   indexes the challenge with Galvanize's own parser, and deploys it as a player would start an instance:
   Galvanize runs its own playbook and returns the connection information. `default_resource_limits` from
   `.challenge-ci.yml` are given to Galvanize as its defaults. Differences from production: Ansible runs
   inside the Galvanize container instead of over SSH, the instancer host is `ci.test`, and websites are
   served over plain HTTP by CI's Traefik (production adds TLS). CI then connects the way players do:
   through Traefik for websites (`E-ROUTING`), to the published port otherwise.
   (`deploy_engine: emulated` renders the compose project in Python instead, without Galvanize or Traefik.)
3. **Probe.** CI waits for every container to run (and be healthy, if it has a
   healthcheck), then reads the sockets each endpoint service listens on. A
   declared port must be open on all interfaces (`E-PORT-LOOPBACK` when it
   only listens on 127.0.0.1, `E-PORT-NOT-LISTENING` when nothing listens on
   it). CI then connects from another container; an `http` endpoint must answer
   HTTP.
4. **Footprint.** After 10 idle seconds, CI measures the instance's RAM and CPU, adds up its image sizes and
   reports them with its time to be ready (projected for `expected_teams`, checked against `budgets`).
5. **Second instance.** Unless the challenge is `unique`, Galvanize deploys it for a second team next to the
   first, and CI checks both (`E-ISOLATION`).
6. **Restart.** CI restarts the containers and checks they come back (`E-RESTART`).
7. **Solve.** See the [solver spec](solver-spec.md). The solver runs after the restart.
