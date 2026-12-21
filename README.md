# seizu-cartography-worker

A container image that runs [cartography](https://github.com/cartography-cncf/cartography)
for [Seizu](https://github.com/mappedsky/seizu)'s scheduled syncs: upstream
cartography, pinned, plus a small [Temporal](https://temporal.io) activity worker.

Schedules and orchestration belong to
[seizu-cartography-worker-plugin](https://github.com/mappedsky/seizu-cartography-worker-plugin),
which Seizu's image includes. The two talk over the
[`seizu-cartography/1`](https://github.com/mappedsky/seizu-cartography-worker-plugin/blob/main/protocol/README.md)
protocol: this worker says which modules it can run, then runs the ones it is
asked to. **Its version, and so cartography's, is independent of Seizu's.**

## Running it

```bash
docker run \
  -e TEMPORAL_ADDRESS=temporal:7233 \
  -e CARTOGRAPHY_NEO4J_URI=bolt://neo4j:7687 \
  -e CARTOGRAPHY_ENABLED_MODULES=github,cve \
  -e CARTOGRAPHY_GITHUB_CONFIG=... \
  ghcr.io/mappedsky/seizu-cartography-worker:1.0.0
```

It makes outbound connections only: to Temporal, the graph database, and the
services its modules read. Run as many replicas as you like; runs of one module
never overlap.

### Tags

| Tag | Published from |
|---|---|
| `1.0.0`, `1.0`, `latest` | A `v1.0.0` release |
| `1.0.0-cartography0.145.0` | The same image, naming its cartography release |
| `edge` | The latest commit on `main` |
| `sha-<commit>` | Every commit on `main`, and every release |

Images carry a signed provenance attestation:

```bash
gh attestation verify oci://ghcr.io/mappedsky/seizu-cartography-worker:1.0.0 \
  --repo mappedsky/seizu-cartography-worker
```

## Configuration

| Variable | Default | What it controls |
|---|---|---|
| `TEMPORAL_ADDRESS` | `localhost:7233` | Temporal's frontend |
| `TEMPORAL_NAMESPACE` | `default` | The namespace Seizu uses |
| `CARTOGRAPHY_TASK_QUEUE` | `seizu-cartography` | The task queue to poll. Set the same value on Seizu's web service and Temporal worker |
| `CARTOGRAPHY_ENABLED_MODULES` | all | Comma-separated modules this worker may run. `create-indexes` and `analysis` are always allowed |
| `CARTOGRAPHY_NEO4J_URI` | required | The graph database, e.g. `bolt://neo4j:7687` |
| `CARTOGRAPHY_NEO4J_USER`, `CARTOGRAPHY_NEO4J_PASSWORD` | none | Its credentials, when it needs them |
| `CARTOGRAPHY_STATSD_ENABLED`, `CARTOGRAPHY_STATSD_HOST` | off | Cartography's metrics |
| `LOG_LEVEL` | `INFO` | The worker's own log level |

### Modules and credentials

[docs/modules.md](docs/modules.md) lists every module with its params and the
variables it needs. All of them start with `CARTOGRAPHY_`; where an SDK insists on
its own name, the worker translates (`CARTOGRAPHY_AWS_PROFILE` becomes
`AWS_PROFILE` for the AWS module's run, and only there). Set credentials for the
modules you enable and no others.

Some need more than a variable:

- **GitHub:** `CARTOGRAPHY_GITHUB_CONFIG` is cartography's whole GitHub
  configuration, base64-encoded JSON with the token inside, not a bare token.
  `CARTOGRAPHY_GITHUB_TOKEN` is a deprecated name for the same value.
- **Okta:** a run with `okta_client_id` signs in as an OAuth service app with
  `CARTOGRAPHY_OKTA_PRIVATE_KEY` (PEM or JWK) instead of the API key.
- **Anthropic:** a run with `anthropic_federation_rule_id` (and
  `anthropic_organization_id`, `anthropic_service_account_id`) uses workload
  identity federation with the mounted token below instead of the API key.
- **Azure and Microsoft:** delegated user authentication is not supported. Use a
  service principal.

### Files

Every path is fixed. Mount what the enabled modules read:

| Path | Read by |
|---|---|
| `/etc/cartography/permission_relationships.yaml`, `azure_…`, `gcp_…` | AWS, Azure and GCP. The image holds cartography's defaults |
| `/etc/cartography/gcp-credentials.json` | GCP, and Kubernetes' `gke_clusters`, when `CARTOGRAPHY_GOOGLE_APPLICATION_CREDENTIALS` names it |
| `/etc/cartography/kube.config` | Kubernetes |
| `/var/cartography/.oci/config` | OCI, when `CARTOGRAPHY_OCI_CONFIG_FILE` names it |
| `/etc/cartography/reports/<module>` | Report-driven modules, such as Trivy, Syft and BBOT |
| `/etc/cartography/analysis` | `analysis`: your own analysis jobs |
| `/var/run/secrets/cartography/anthropic/token` | Anthropic workload identity federation |

## Security model

- **The worker trusts no payload.** Anyone who can write to the task queue can
  send one, so every run is checked here against the module allowlist and the
  registry, whatever Seizu checked before.
- **Users choose modules and params, never commands.** The worker builds the
  argument list itself and never uses a shell. No param can name a variable, a
  file, or the graph database.
- **Each run sees its own module's variables only**, plus a minimal base
  environment.
- **Nothing of Seizu's is here:** no code, settings or credentials.
- **Every input is pinned:** images by digest, Python packages by hash, actions
  and hooks by commit. The image runs as uid 10001.

Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## Developing

```bash
make test    # unit tests, including the protocol checker against this code
make lint    # pre-commit on every file, including mypy
make check   # build the image, then check it against cartography and the protocol
make docs    # regenerate docs/modules.md
```

### Upgrading cartography

1. Change the release and digest in the `Dockerfile`, and `CARTOGRAPHY_VERSION`
   in `seizu_cartography_worker/registry.py`.
2. Run `make check`. It lists every module and flag that was added, renamed or
   removed, and has the new CLI parse every module's default command.
3. Review each one in the registry. A flag that is a credential, a path or an
   address becomes a fixed argument, never a param.
4. Run `make docs`, raise the version in `pyproject.toml` and
   `seizu_cartography_worker/__init__.py`, and tag `v<version>` after merging.

Seizu and the plugin need no change.
