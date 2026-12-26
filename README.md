# seizu-cartography-worker

A container image that runs [cartography](https://github.com/cartography-cncf/cartography)
for [Seizu](https://github.com/mappedsky/seizu)'s scheduled syncs: upstream
cartography, pinned, plus a small [Temporal](https://temporal.io) activity worker.

Schedules and orchestration belong to
[seizu-cartography-worker-plugin](https://github.com/mappedsky/seizu-cartography-worker-plugin),
which Seizu's image includes. This image installs the same plugin, for the list of
modules and options a sync may use, and checks every run against it.

## Versions

The Git tag sets the worker image version. It starts with the Cartography release in the image,
with an optional fourth number for worker fixes. The separately pinned plugin defines which workflow payloads the
worker can run.

**Upgrade the worker first, then Seizu.** Each worker runs syncs from its installed plugin
version and the versions it lists in `compatibility.py`. It logs those versions when it starts.

A sync from any unlisted plugin version fails with an
error naming the versions, before anything runs. The next scheduled run after the
upgrade works as usual.

## Running it

```bash
docker run \
  -e TEMPORAL_ADDRESS=temporal:7233 \
  -e CARTOGRAPHY_NEO4J_URI=bolt://neo4j:7687 \
  -e CARTOGRAPHY_ENABLED_MODULES=github,cve \
  -e CARTOGRAPHY_GITHUB_CONFIG=... \
  ghcr.io/mappedsky/seizu-cartography-worker:0.146.0
```

It makes outbound connections only: to Temporal, the graph database, and the
services its modules read. Run as many replicas as you like; runs of one module
never overlap.

### Tags

| Tag | Published from |
|---|---|
| `0.146.0`, `latest` | The `v0.146.0` release |
| `edge` | The latest commit on `main` |
| `sha-<commit>` | Every commit on `main`, and every release |

Images carry a signed provenance attestation:

```bash
gh attestation verify oci://ghcr.io/mappedsky/seizu-cartography-worker:0.146.0 \
  --repo mappedsky/seizu-cartography-worker
```

## Configuration

| Variable | Default | What it controls |
|---|---|---|
| `TEMPORAL_ADDRESS` | `localhost:7233` | Temporal's frontend |
| `TEMPORAL_NAMESPACE` | `default` | The namespace Seizu uses |
| `CARTOGRAPHY_TASK_QUEUE` | `seizu-cartography` | The task queue to poll. Set the same value on Seizu's web service and Temporal worker |
| `CARTOGRAPHY_ENABLED_MODULES` | all | Comma-separated modules this worker may run. Set the same value on Seizu to limit its form. `create-indexes` and `analysis` are always allowed |
| `CARTOGRAPHY_NEO4J_URI` | required | The graph database, e.g. `bolt://neo4j:7687` |
| `CARTOGRAPHY_NEO4J_USER`, `CARTOGRAPHY_NEO4J_PASSWORD` | none | Its credentials, when it needs them |
| `CARTOGRAPHY_STATSD_ENABLED`, `CARTOGRAPHY_STATSD_HOST` | off | Cartography's metrics |
| `LOG_LEVEL` | `INFO` | The worker's own log level |

The worker writes one JSON log record per line to stderr. It groups Python tracebacks from Cartography's
subprocess output into a single record, splitting unusually large tracebacks into bounded records.

### Modules and credentials

[The plugin's module list](https://github.com/mappedsky/seizu-cartography-worker-plugin/blob/main/docs/modules.md) has every module with its params and the
variables it needs. All of them start with `CARTOGRAPHY_`; where an SDK insists on
its own name, the worker translates (`CARTOGRAPHY_AWS_PROFILE` becomes
`AWS_PROFILE` for the AWS module's run, and only there). Set credentials for the
modules you enable and no others.

**Addresses are variables too**, such as `CARTOGRAPHY_GITLAB_URL` for a self-hosted
GitLab or `CARTOGRAPHY_WIZ_GRAPHQL_URL`. The module list says which are required and
what the others default to.

Some need more than a variable:

- **OCI registries:** See the [worker allowlist and credentials example](#oci-registry-allowlist).
- **Trivy:** `CARTOGRAPHY_TRIVY_SOURCE` can be `s3://bucket/prefix/`, such as the
  location [seizu-trivy-worker](https://github.com/mappedsky/seizu-trivy-worker)
  writes to. End it with `/`: S3 matches by prefix, so `trivy` also matches
  `trivy-old/`. Runs use the `CARTOGRAPHY_AWS_*` variables, or the instance's IAM
  role, and need `s3:ListBucket` on the bucket and `s3:GetObject` under the prefix.
- **A role for the pod or task:** the variables your platform sets have no effect until
  you set them again under their `CARTOGRAPHY_` names. For EKS Pod Identity those are
  `AWS_CONTAINER_CREDENTIALS_FULL_URI` and `AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE`, for
  IRSA `AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE`, and for ECS
  `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`.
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
| `/etc/cartography/reports/<module>` | Report-driven modules, such as Syft and BBOT, and Trivy unless `CARTOGRAPHY_TRIVY_SOURCE` is set |
| `/etc/cartography/analysis` | `analysis`: your own analysis jobs |
| `/var/run/secrets/cartography/anthropic/token` | Anthropic workload identity federation |

## Security model

- **The worker trusts no payload.** Anyone who can write to the task queue can
  send one, so every run is checked here against the module allowlist and the
  registry, whatever Seizu checked before.
- **Users choose modules and params, never commands.** The worker builds the
  argument list itself and never uses a shell. No param can name a variable, a
  file, or the graph database, or say which server a module connects to, since that
  server is sent the module's credentials.
- **Each run sees its own module's variables only**, plus a minimal base
  environment.
- **Nothing of Seizu's is here** but the plugin package: no settings or credentials.
- **Every input is pinned:** images by digest, Python packages by hash, actions
  and hooks by commit. The image runs as uid 10001.

Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## Developing

```bash
make test    # unit tests, including the plugin's workflow against this code
make lint    # pre-commit on every file, including mypy
make check   # build the image, then run the plugin's workflow on it
```

### Upgrading cartography

Release the plugin for the new Cartography first. [Plugin upgrade guide](https://github.com/mappedsky/seizu-cartography-worker-plugin#upgrading-cartography)

1. Change the release and digest in the `Dockerfile`.
2. Pin the plugin's new version in `pyproject.toml` and run `uv lock`.
3. Update `COMPATIBLE_PLUGIN_VERSIONS` in `seizu_cartography_worker/compatibility.py`,
   as below.
4. Run `make check`. The build fails if the plugin is for another cartography.
5. Merge, and tag `v<version>` using the Cartography release as the version prefix.

For a worker-only fix, add or raise the fourth number in the Git tag. The installed plugin and compatibility list
continue to determine which payloads the worker accepts.

### OCI registry allowlist

Set `CARTOGRAPHY_OCI_REGISTRIES` on the Cartography worker to a JSON object keyed by registry ID.
The Seizu services need workflow plugin `0.146.0.2` or a compatible release. Upgrade the
Cartography worker before upgrading the workflow plugin.

```json
{
  "ghcr": {"url": "https://ghcr.io"},
  "internal": {
    "url": "https://registry.example.com",
    "authenticated": true
  }
}
```

#### Example for an authenticated registry

In Helm, configure the HTTPS endpoint under the `internal` profile and reference the existing
Cartography worker Secret.

```yaml
cartographyWorker:
  enabled: true
  ociRegistries:
    internal:
      url: https://registry.example.com
      authenticated: true
  secrets:
    create: false
    existingSecret: seizu-cartography
```

Add these entries to the `seizu-cartography` Secret in the worker's namespace.
Supply the registry password or access token through your secret manager.

```yaml
stringData:
  CARTOGRAPHY_OCI_REGISTRY_INTERNAL_USERNAME: inventory
  CARTOGRAPHY_OCI_REGISTRY_INTERNAL_PASSWORD: "<registry password or access token>"
```

The chart injects these Secret keys as environment variables on the Cartography worker.
For a standalone worker, set the same two environment variables in its container.
The worker uppercases the profile ID and replaces hyphens with underscores.
For this example, `internal` becomes `INTERNAL`. Profiles are anonymous by default.

#### Matching registry hosts

The worker matches each query hostname to one profile and skips any unapproved host with a warning.
Query-driven inventory requires a non-empty allowlist and at least one approved host.
Use `query_host` if the query names the registry differently from the URL host.
Each query row must supply the full repository list for that host. Use one authoritative
inventory source per host because Cartography treats omissions from a successful run as stale inventory.
Only trusted senders should be able to write to the worker's Temporal task queue. A sender can select
any configured profile and supply its repository list. Use read-only registry credentials scoped to
repositories that may be inventoried in the shared graph. Use TLS on both the registry and its token service.
A repository list that exceeds the operating system's command-line limit fails before the sync starts.
Splitting the list across runs would cause each run to clean up repositories omitted from its own list.
Cartography 0.146.0 reads every tag in each repository. Large or anonymous Docker Hub inventories
can hit rate limits. A missing or inaccessible repository can fail the host sync before cleanup.
Hosts absent from the query or removed from the allowlist retain their previous inventory.
With older workflow plugin versions and an empty profile map, the worker still supports
the single-registry setup with `CARTOGRAPHY_OCI_REGISTRY_URL`.
To authenticate in that setup, use an HTTPS URL and put `CARTOGRAPHY_OCI_REGISTRY_USERNAME` and
`CARTOGRAPHY_OCI_REGISTRY_PASSWORD` in the worker Secret. Replace OCI module runs that specify
`oci_registry_username` before upgrading. The worker rejects payloads that supply a username,
including payloads from older supported workflow plugin versions.

### Which plugin versions are compatible

Add the version you are replacing, and keep an older one listed, only if **every sync it
could have saved does the same thing here**. Compare `registry.py` between the two:

- No module or param is gone, and no param accepts less than it did.
- No default changed, and no param means something else. A saved sync holds only what
  the user set; this worker's registry supplies the rest.
- No payload field in `payloads.py` changed meaning.
- Cartography itself did not change what an existing param does.

A new worker setting is fine if leaving it unset changes nothing.

A worker may also list a newer plugin revision after checking its payloads against
the installed registry and verifying any added parameters in the worker. Use an exact version.

If any of these fails, remove that version and all older ones. If you can't tell, leave
it out: a refused sync is visible, and a changed one is not.
