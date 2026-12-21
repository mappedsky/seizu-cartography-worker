# Agent Guidelines

This repository builds the image that runs cartography for Seizu's scheduled
syncs. It implements `seizu-cartography/1`, which belongs to
mappedsky/seizu-cartography-worker-plugin (`protocol/`): a behaviour change the
protocol does not describe is a change there first.

## Layout

| Path | What it is |
|---|---|
| `seizu_cartography_worker/registry.py` | Every module, param and credential variable, and how they become a command. **The security boundary** |
| `…/activities.py` | The two protocol activities: describe, and run one module as a subprocess |
| `…/describe.py`, `…/payloads.py`, `…/worker.py` | The published description, the payloads, the entry point |
| `…/contract_check.py` | Compares the registry with the installed cartography. Runs inside the image |
| `conformance/` | Vendored from the plugin repository at the commit in `conformance/SOURCE`. Never edit by hand; refresh with `scripts/sync-conformance.sh <sha>` |
| `docs/modules.md` | Generated from the registry by `make docs` |

## Rules

- **Check every payload here.** Validation in Seizu is a courtesy to users; a
  payload can come from anyone who can write to the task queue.
- **A param never names** an environment variable, a path, a command or the graph
  database. Those are `fixed_argv`. Credentials go through cartography's
  `--*-env-var` flags with fixed `CARTOGRAPHY_*` names.
- **Never a shell**, and values always join their flag in one token.
- **Every flag is accounted for:** emitted, or listed in `unsupported_flags` with
  the reason. `contract_check` fails otherwise.
- **`registry.py` and `payloads.py` use the standard library only**, and nothing
  imports cartography or Seizu.
- **Pin everything:** images by digest, packages through `uv.lock`, releases at
  least seven days old.
- **Workflows** start from `permissions: {}`, grant per job, and check out with
  `persist-credentials: false`. `zizmor` and `actionlint` run in pre-commit.

## Commands

```bash
make test     # pytest
make lint     # pre-commit on every file
make check    # build, then scripts/check-image.sh
make docs     # after changing the registry
```

After editing `pyproject.toml`, run `uv lock` and commit both files together.
README.md has the steps for a cartography upgrade.
