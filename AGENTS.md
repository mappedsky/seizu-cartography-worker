# Agent Guidelines

This repository builds the image that runs cartography for Seizu's scheduled
syncs. What may be run, and the payloads, are in
mappedsky/seizu-cartography-worker-plugin, which this image installs: a new module,
param or payload field is a change there first.

## Layout

| Path | What it is |
|---|---|
| `Dockerfile` | Upstream cartography, the locked dependencies and the worker. Building it checks the plugin's registry against the image's cartography |
| `seizu_cartography_worker/activities.py` | The Temporal activity: checks one module run, then runs it as a subprocess |
| `seizu_cartography_worker/compatibility.py` | The plugin versions this worker runs syncs from |
| `seizu_cartography_worker/worker.py` | The entry point |
| `scripts/check-image.sh`, `scripts/check_sync.py` | Run the plugin's workflow on a built image |

## Rules

- **Check every payload here.** Validation in Seizu is a courtesy to users; a
  payload can come from anyone who can write to the task queue.
- **Run nothing from a plugin version that is not listed** in `compatibility.py`. The
  check comes first. Review that list on every plugin upgrade, with the rule in
  README.md; never widen it to a range.
- **Service addresses come from the worker's environment**, through the plugin's
  `addresses`, never from a payload: a module's credentials are sent there.
- **Import only the plugin's `registry` and `payloads`.** Its other modules need
  Seizu. Never copy the registry here.
- **The Git release tag starts with the base image's Cartography version.** Worker fixes use an optional fourth
  number. The installed plugin's version and the compatibility list determine which payloads the worker accepts.
  Tests and the build check that the plugin matches the base image's Cartography release.
- **Never a shell**, and nothing imports cartography.
- **Pin everything:** images by digest, packages through `uv.lock`, releases at
  least seven days old except the plugin's.
- **Workflows** start from `permissions: {}`, grant per job, and check out with
  `persist-credentials: false`. `zizmor` and `actionlint` run in pre-commit.

## Commands

```bash
make test     # pytest
make lint     # pre-commit on every file
make check    # build, then scripts/check-image.sh
```

After editing `pyproject.toml`, run `uv lock` and commit both files together.
README.md has the steps for a cartography upgrade.
