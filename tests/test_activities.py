import asyncio
import json
import stat
import time

import pytest
from seizu_cartography_worker_plugin.payloads import CartographyModuleActivityInput
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from seizu_cartography_worker import activities, compatibility
from seizu_cartography_worker.activities import run_cartography_module


def _run(**kwargs) -> CartographyModuleActivityInput:
    """A run as this worker's own plugin version sends it."""
    return CartographyModuleActivityInput(plugin_version=compatibility.PLUGIN_VERSION, **kwargs)


def _write_stub(tmp_path, body: str) -> str:
    """Write an executable stand-in for the cartography CLI."""
    path = tmp_path / "cartography-stub"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def sync_env(monkeypatch, tmp_path):
    """Point the activity at a stub binary and a fixed Neo4j URI."""
    monkeypatch.setenv("CARTOGRAPHY_NEO4J_URI", "bolt://neo4j:7687")
    monkeypatch.delenv("CARTOGRAPHY_NEO4J_USER", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_ENABLED_MODULES", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_OCI_REGISTRIES", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_OCI_REGISTRY_USERNAME", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", raising=False)

    def _use(body: str) -> None:
        monkeypatch.setenv("CARTOGRAPHY_BIN", _write_stub(tmp_path, body))

    return _use


async def test_successful_run_returns_result_with_output_tail(sync_env):
    sync_env('echo "syncing all the things"')
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert result.status == "completed"
    assert result.exit_code == 0
    assert "syncing all the things" in result.output_tail
    assert result.duration_seconds >= 0


async def test_argv_reaches_subprocess_as_single_tokens(sync_env):
    sync_env('for arg in "$@"; do echo "TOKEN:$arg"; done')
    result = await ActivityEnvironment().run(
        run_cartography_module,
        _run(module="aws", params={"aws_requested_syncs": "ec2,s3"}),
    )
    assert "TOKEN:--neo4j-uri=bolt://neo4j:7687" in result.output_tail
    assert "TOKEN:--selected-modules=aws" in result.output_tail
    assert "TOKEN:--aws-requested-syncs=ec2,s3" in result.output_tail


async def test_nonzero_exit_raises_retryable_module_failure(sync_env):
    sync_env('echo "boom"; exit 3')
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert excinfo.value.type == "CartographyModuleFailed"
    assert not excinfo.value.non_retryable
    assert "exited 3" in str(excinfo.value)
    assert "boom" in str(excinfo.value)


async def test_invalid_params_raise_non_retryable_config_error(sync_env):
    sync_env("echo never-runs")
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(
            run_cartography_module,
            _run(module="cve", params={"neo4j_uri": "bolt://evil"}),
        )
    assert excinfo.value.type == "CartographyConfigError"
    assert excinfo.value.non_retryable


async def test_missing_required_env_raises_config_error(sync_env, monkeypatch):
    sync_env("echo never-runs")
    monkeypatch.delenv("CARTOGRAPHY_GITHUB_CONFIG", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_GITHUB_TOKEN", raising=False)
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="github", params={}))
    assert excinfo.value.type == "CartographyConfigError"
    assert "CARTOGRAPHY_GITHUB_CONFIG" in str(excinfo.value)


async def test_missing_neo4j_uri_raises_config_error(sync_env, monkeypatch):
    sync_env("echo never-runs")
    monkeypatch.delenv("CARTOGRAPHY_NEO4J_URI")
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert excinfo.value.type == "CartographyConfigError"


async def test_subprocess_env_is_scrubbed(sync_env, monkeypatch):
    sync_env("env | cut -d= -f1")
    monkeypatch.setenv("CARTOGRAPHY_GITHUB_CONFIG", "gh-config")
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-leak")
    monkeypatch.setenv("REMEDIATION_GITHUB_TOKEN", "must-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-leak")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="github", params={}))
    names = set(result.output_tail.split())
    assert "CARTOGRAPHY_GITHUB_CONFIG" in names
    assert "PATH" in names
    assert "REMEDIATION_GITHUB_TOKEN" not in names
    assert "ANTHROPIC_API_KEY" not in names
    assert "GITHUB_TOKEN" not in names
    # The activity's own config vars don't leak into the subprocess either.
    assert "CARTOGRAPHY_NEO4J_URI" not in names


async def test_alternate_authentication_swaps_the_declared_credentials(sync_env, monkeypatch):
    sync_env("env | cut -d= -f1")
    monkeypatch.setenv("CARTOGRAPHY_OKTA_PRIVATE_KEY", "pem")
    monkeypatch.setenv("CARTOGRAPHY_OKTA_API_KEY", "api-key")
    result = await ActivityEnvironment().run(
        run_cartography_module,
        _run(module="okta", params={"okta_org_id": "acme", "okta_client_id": "0oa1"}),
    )
    names = set(result.output_tail.split())
    assert "CARTOGRAPHY_OKTA_PRIVATE_KEY" in names
    # The replaced API key never reaches the subprocess.
    assert "CARTOGRAPHY_OKTA_API_KEY" not in names


async def test_alternate_authentication_requires_its_own_credential(sync_env, monkeypatch):
    sync_env("echo never-runs")
    monkeypatch.delenv("CARTOGRAPHY_OKTA_PRIVATE_KEY", raising=False)
    monkeypatch.setenv("CARTOGRAPHY_OKTA_API_KEY", "api-key")
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(
            run_cartography_module,
            _run(module="okta", params={"okta_org_id": "acme", "okta_client_id": "0oa1"}),
        )
    assert excinfo.value.type == "CartographyConfigError"
    assert "CARTOGRAPHY_OKTA_PRIVATE_KEY" in str(excinfo.value)


async def test_gke_reads_translated_google_credentials(sync_env, monkeypatch):
    sync_env("env | cut -d= -f1")
    monkeypatch.setenv("CARTOGRAPHY_GOOGLE_APPLICATION_CREDENTIALS", "/etc/cartography/gcp-credentials.json")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="kubernetes", params={}))
    assert "GOOGLE_APPLICATION_CREDENTIALS" in set(result.output_tail.split())


async def test_sdk_env_is_translated_from_prefixed_worker_name(sync_env, monkeypatch):
    sync_env("env | cut -d= -f1")
    monkeypatch.setenv("CARTOGRAPHY_AWS_PROFILE", "audit")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="aws", params={}))
    names = set(result.output_tail.split())
    assert "AWS_PROFILE" in names
    assert "CARTOGRAPHY_AWS_PROFILE" not in names


@pytest.mark.parametrize("module", ["aws", "trivy"])
async def test_eks_pod_identity_reaches_the_aws_sdk(sync_env, monkeypatch, module):
    # Only these: output is logged, and the rest holds the developer's own credentials.
    sync_env("env | grep -E '^AWS_CONTAINER_(CREDENTIALS_FULL_URI|AUTHORIZATION_TOKEN_FILE)='")
    uri = "http://169.254.170.23/v1/credentials"
    token_file = "/var/run/secrets/pods.eks.amazonaws.com/serviceaccount/eks-pod-identity-token"
    monkeypatch.setenv("CARTOGRAPHY_AWS_CONTAINER_CREDENTIALS_FULL_URI", uri)
    monkeypatch.setenv("CARTOGRAPHY_AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE", token_file)
    result = await ActivityEnvironment().run(run_cartography_module, _run(module=module, params={}))
    env = set(result.output_tail.split())
    assert f"AWS_CONTAINER_CREDENTIALS_FULL_URI={uri}" in env
    assert f"AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE={token_file}" in env


async def test_deprecated_github_token_alias_becomes_prefixed_config(sync_env, monkeypatch, caplog):
    sync_env("env | cut -d= -f1")
    monkeypatch.delenv("CARTOGRAPHY_GITHUB_CONFIG", raising=False)
    monkeypatch.setenv("CARTOGRAPHY_GITHUB_TOKEN", "legacy-base64-config")
    with caplog.at_level("WARNING", logger="seizu_cartography_worker.activities"):
        result = await ActivityEnvironment().run(run_cartography_module, _run(module="github", params={}))
    names = set(result.output_tail.split())
    assert "CARTOGRAPHY_GITHUB_CONFIG" in names
    assert "CARTOGRAPHY_GITHUB_TOKEN" not in names
    assert "CARTOGRAPHY_GITHUB_TOKEN is deprecated" in caplog.text


async def test_preferred_github_config_wins_over_deprecated_alias(sync_env, monkeypatch):
    sync_env('printf "%s" "$CARTOGRAPHY_GITHUB_CONFIG"')
    monkeypatch.setenv("CARTOGRAPHY_GITHUB_CONFIG", "preferred-config")
    monkeypatch.setenv("CARTOGRAPHY_GITHUB_TOKEN", "legacy-config")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="github", params={}))
    assert result.output_tail == "preferred-config"


async def test_neo4j_auth_flags_added_without_password_in_argv(sync_env, monkeypatch):
    sync_env('for arg in "$@"; do echo "TOKEN:$arg"; done; env | cut -d= -f1')
    monkeypatch.setenv("CARTOGRAPHY_NEO4J_USER", "neo4j")
    monkeypatch.setenv("CARTOGRAPHY_NEO4J_PASSWORD", "hunter2")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert "TOKEN:--neo4j-user=neo4j" in result.output_tail
    assert "TOKEN:--neo4j-password-env-var=NEO4J_PASSWORD" in result.output_tail
    assert "hunter2" not in result.output_tail  # value only in env, never argv
    assert "NEO4J_PASSWORD" in result.output_tail.split()


async def test_subprocess_output_is_mirrored_to_log_with_module_prefix(sync_env, caplog):
    sync_env('echo "line one"; echo "line two"')
    with caplog.at_level("INFO", logger="seizu_cartography_worker.activities"):
        await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    mirrored = [r.getMessage() for r in caplog.records if r.getMessage().startswith("cartography[cve]")]
    assert "cartography[cve] line one" in mirrored
    assert "cartography[cve] line two" in mirrored
    # Lifecycle messages keep the run context visible in the message.
    lifecycle = [r.getMessage() for r in caplog.records if "cartography sync" in r.getMessage().lower()]
    assert any("module=cve" in m and "workflow=" in m for m in lifecycle)


@pytest.mark.parametrize("after_traceback", [b"", b"\nERROR:cartography.cli:sync failed\n"])
async def test_subprocess_traceback_is_one_log_record(after_traceback, caplog):
    traceback = (
        b"Traceback (most recent call last):\n"
        b'  File "worker.py", line 1, in get_reports\n'
        b"    list_reports()\n"
        b"botocore.exceptions.ClientError: AccessDenied\n\n"
        b"The above exception was the direct cause of the following exception:\n\n"
        b"Traceback (most recent call last):\n"
        b'  File "worker.py", line 2, in run_sync\n'
        b"    get_reports()\n"
        b"RuntimeError: sync failed"
    )
    raw = b"INFO:cartography.cli:starting sync\n" + traceback + after_traceback
    stream = asyncio.StreamReader()
    stream.feed_data(raw)
    stream.feed_eof()
    tail = activities._TailBuffer()

    with caplog.at_level("INFO", logger="seizu_cartography_worker.activities"):
        await activities._drain(stream, tail, "trivy")

    records = [(record.levelname, record.getMessage()) for record in caplog.records]
    expected = [
        ("INFO", "cartography[trivy] INFO:cartography.cli:starting sync"),
        ("ERROR", f"cartography[trivy] {traceback.decode()}"),
    ]
    if after_traceback:
        expected.append(("ERROR", "cartography[trivy] ERROR:cartography.cli:sync failed"))
    assert records == expected
    assert tail.text() == raw.decode()


async def test_large_subprocess_tracebacks_are_split_without_losing_frames(monkeypatch, caplog):
    monkeypatch.setattr(activities, "_LOG_TRACEBACK_MAX_BYTES", 100)
    frames = [f'  File "worker.py", line {line}, in get_reports' for line in range(1, 6)]
    traceback = "\n".join(["Traceback (most recent call last):", *frames, "RuntimeError: sync failed"])
    stream = asyncio.StreamReader()
    stream.feed_data(traceback.encode())
    stream.feed_eof()

    await activities._drain(stream, activities._TailBuffer(), "trivy")

    records = [record.getMessage().removeprefix("cartography[trivy] ") for record in caplog.records]
    assert len(records) > 1
    assert all(len(record.encode()) <= 100 for record in records)
    assert "\n".join(records) == traceback


async def test_timeout_terminates_subprocess(sync_env):
    sync_env("sleep 30")
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(
            run_cartography_module,
            _run(module="cve", params={}, timeout_seconds=1),
        )
    assert excinfo.value.type == "CartographyModuleFailed"
    assert "timed out" in str(excinfo.value)


async def test_worker_side_enabled_modules_allowlist(sync_env, monkeypatch):
    sync_env("echo ok")
    monkeypatch.setenv("CARTOGRAPHY_ENABLED_MODULES", "github")
    monkeypatch.setenv("CARTOGRAPHY_GITHUB_CONFIG", "gh-config")
    # Disabled module → non-retryable config error even though it's registered.
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert excinfo.value.type == "CartographyConfigError"
    assert excinfo.value.non_retryable
    assert "CARTOGRAPHY_ENABLED_MODULES" in str(excinfo.value)
    # Enabled module runs; structural stages are always allowed.
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="github", params={}))
    assert result.status == "completed"
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="analysis", params={}))
    assert result.status == "completed"


async def test_worker_side_allowlist_uses_shared_whitespace_parsing(sync_env, monkeypatch):
    sync_env("echo ok")
    monkeypatch.setenv("CARTOGRAPHY_ENABLED_MODULES", " cve , github ")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}))
    assert result.status == "completed"


async def test_a_timeout_stops_what_the_run_started(sync_env, monkeypatch):
    monkeypatch.setattr(activities, "_TERMINATE_GRACE_SECONDS", 0.5)
    # The child ignores SIGTERM and outlives its parent.
    sync_env("(trap '' TERM; exec sleep 60) & echo started; wait")
    began = time.monotonic()
    with pytest.raises(ApplicationError, match="timed out"):
        await ActivityEnvironment().run(run_cartography_module, _run(module="cve", params={}, timeout_seconds=1))
    assert time.monotonic() - began < 10


async def test_cancellation_stops_the_run(sync_env, tmp_path):
    started = tmp_path / "started"
    finished = tmp_path / "finished"
    sync_env(f"touch {started}; (sleep 2; touch {finished}) & wait")
    env = ActivityEnvironment()
    run = asyncio.create_task(env.run(run_cartography_module, _run(module="cve", params={})))
    async with asyncio.timeout(10):
        while not started.exists():
            await asyncio.sleep(0.02)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    await asyncio.sleep(2.5)
    assert not finished.exists()


@pytest.mark.parametrize("sender", ["0.144.0", "0.146.0.99", "0.147.0", ""])
async def test_a_run_from_an_unlisted_plugin_version_is_refused(sync_env, tmp_path, sender):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(
            run_cartography_module, CartographyModuleActivityInput(module="cve", plugin_version=sender)
        )
    assert excinfo.value.type == "CartographyVersionMismatch" and excinfo.value.non_retryable
    assert compatibility.PLUGIN_VERSION in str(excinfo.value) and (sender or "no version sent") in str(excinfo.value)
    assert not ran.exists()


async def test_a_run_from_a_listed_plugin_version_runs(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setattr(compatibility, "COMPATIBLE_PLUGIN_VERSIONS", ("0.144.0",))
    run = CartographyModuleActivityInput(module="cve", plugin_version="0.144.0")
    assert (await ActivityEnvironment().run(run_cartography_module, run)).status == "completed"


def _oci_run(**params):
    return CartographyModuleActivityInput(module="oci_registry", plugin_version="0.146.0.2", params=params)


def _query_oci_run(host, *repositories):
    return _oci_run(oci_registry_query_host=host, oci_registry_query_repositories=list(repositories))


async def test_registry_runs_use_the_selected_scope_and_only_its_own_credentials(sync_env, monkeypatch, caplog):
    caplog.set_level("INFO", logger=activities.logger.name)
    sync_env(
        'printf "%s\\n" "$@"\n'
        'test -z "${CARTOGRAPHY_OCI_REGISTRY_INTERNAL_PASSWORD:-}" || exit 1\n'
        'case "$CARTOGRAPHY_OCI_REGISTRY_PASSWORD" in internal-password) echo authenticated ;; "") echo anonymous ;;'
        " *) exit 1 ;; esac"
    )
    monkeypatch.setenv(
        "CARTOGRAPHY_OCI_REGISTRIES",
        json.dumps(
            {
                "ghcr": {"url": "https://ghcr.io"},
                "internal": {"url": "https://internal.example", "authenticated": True},
            }
        ),
    )
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://legacy.example")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_USERNAME", "legacy-user")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", "legacy-password")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_INTERNAL_USERNAME", "inventory")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_INTERNAL_PASSWORD", "internal-password")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_GHCR_PASSWORD", "unused-password")
    private, public = await asyncio.gather(
        ActivityEnvironment().run(run_cartography_module, _query_oci_run("internal.example", "team/app")),
        ActivityEnvironment().run(
            run_cartography_module, _query_oci_run("GHCR.IO", "mappedsky/seizu", "mappedsky/seizu-trivy-worker")
        ),
    )
    assert "--oci-registry-url=https://internal.example" in private.output_tail
    assert "--oci-registry-username=inventory" in private.output_tail
    assert "authenticated" in private.output_tail
    assert "--oci-registry-url=https://ghcr.io" in public.output_tail
    assert "--oci-registry-username" not in public.output_tail
    assert "--oci-registry-repositories=mappedsky/seizu,mappedsky/seizu-trivy-worker" in public.output_tail
    assert "anonymous" in public.output_tail
    for result in (private, public):
        assert "legacy-user" not in result.output_tail
        assert "internal-password" not in result.output_tail
        assert "legacy-password" not in result.output_tail
        assert "--oci-registry-query-host" not in result.output_tail
    audit = next(record for record in caplog.records if "--oci-registry-username=" in record.getMessage())
    assert "--oci-registry-username=[redacted]" in audit.getMessage()
    assert "--oci-registry-username=[redacted]" in audit.argv


async def test_legacy_registry_runs_still_use_fixed_worker_url(sync_env, monkeypatch):
    sync_env('printf "%s\\n" "$@"')
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://ghcr.io")
    result = await ActivityEnvironment().run(
        run_cartography_module, _run(module="oci_registry", params={"oci_registry_repositories": "mappedsky/seizu"})
    )
    assert "--oci-registry-url=https://ghcr.io" in result.output_tail
    assert "--oci-registry-repositories=mappedsky/seizu" in result.output_tail


async def test_legacy_registry_uses_worker_credentials(sync_env, monkeypatch):
    sync_env('test "$CARTOGRAPHY_OCI_REGISTRY_PASSWORD" = legacy-secret-value && printf "%s\\n" "$@"')
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://ghcr.io")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_USERNAME", "registry-user")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", "legacy-secret-value")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="oci_registry"))
    assert "--oci-registry-username=registry-user" in result.output_tail
    assert "legacy-secret-value" not in result.output_tail


async def test_legacy_registry_rejects_workflow_supplied_username(sync_env, monkeypatch, tmp_path):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://ghcr.io")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_USERNAME", "registry-user")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", "registry-password")
    run = _run(module="oci_registry", params={"oci_registry_username": "other-user"})
    with pytest.raises(ApplicationError, match="configure it in the worker Secret") as excinfo:
        await ActivityEnvironment().run(run_cartography_module, run)
    assert excinfo.value.type == "CartographyConfigError" and excinfo.value.non_retryable
    assert not ran.exists()


async def test_legacy_registry_requires_both_credentials(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://ghcr.io")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", "registry-password")
    with pytest.raises(ApplicationError, match="Set both CARTOGRAPHY_OCI_REGISTRY_USERNAME"):
        await ActivityEnvironment().run(run_cartography_module, _run(module="oci_registry"))


async def test_legacy_registry_rejects_credentials_over_http(sync_env, monkeypatch, tmp_path):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "http://registry.example")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_USERNAME", "registry-user")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_PASSWORD", "registry-password")
    with pytest.raises(ApplicationError, match="requires HTTPS when authenticated") as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="oci_registry"))
    assert excinfo.value.type == "CartographyConfigError" and excinfo.value.non_retryable
    assert not ran.exists()


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"oci_registry_repositories": "mappedsky/other"},
        {
            "oci_registry_query_host": "ghcr.io",
            "oci_registry_query_repositories": ["mappedsky/seizu"],
            "oci_registry_url": "https://unapproved.example",
        },
        {
            "oci_registry_query_host": "ghcr.io",
            "oci_registry_query_repositories": ["mappedsky/seizu"],
            "oci_registry_username": "admin",
        },
    ],
)
async def test_registry_profiles_reject_unapproved_payloads(sync_env, monkeypatch, tmp_path, params):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRIES", '{"ghcr":{"url":"https://ghcr.io"}}')
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _oci_run(**params))
    assert excinfo.value.type == "CartographyConfigError" and excinfo.value.non_retryable
    assert not ran.exists()


async def test_registry_host_cannot_have_two_inventory_scopes(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setenv(
        "CARTOGRAPHY_OCI_REGISTRIES",
        '{"first":{"url":"https://ghcr.io"},"second":{"url":"https://ghcr.io:443"}}',
    )
    with pytest.raises(ApplicationError, match="one profile per registry host"):
        await ActivityEnvironment().run(run_cartography_module, _query_oci_run("ghcr.io", "mappedsky/seizu"))


async def test_registry_credential_names_cannot_overlap(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setenv(
        "CARTOGRAPHY_OCI_REGISTRIES",
        '{"team-registry":{"url":"https://first.example","authenticated":true},'
        '"team_registry":{"url":"https://second.example","authenticated":true}}',
    )
    with pytest.raises(ApplicationError, match="distinct credential prefixes"):
        await ActivityEnvironment().run(run_cartography_module, _query_oci_run("first.example", "team/app"))


async def test_authenticated_registry_requires_both_secrets(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setenv(
        "CARTOGRAPHY_OCI_REGISTRIES", '{"internal":{"url":"https://registry.example","authenticated":true}}'
    )
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_INTERNAL_USERNAME", "inventory")
    monkeypatch.delenv("CARTOGRAPHY_OCI_REGISTRY_INTERNAL_PASSWORD", raising=False)
    with pytest.raises(ApplicationError, match="requires CARTOGRAPHY_OCI_REGISTRY_INTERNAL_USERNAME"):
        await ActivityEnvironment().run(run_cartography_module, _query_oci_run("registry.example", "team/app"))


async def test_query_hostname_alias_uses_worker_owned_endpoint(sync_env, monkeypatch):
    sync_env('printf "%s\\n" "$@"')
    monkeypatch.setenv(
        "CARTOGRAPHY_OCI_REGISTRIES", '{"dockerhub":{"url":"https://registry-1.docker.io","query_host":"docker.io"}}'
    )
    result = await ActivityEnvironment().run(
        run_cartography_module, _query_oci_run("docker.io", "library/alpine", "library/alpine")
    )
    assert "--oci-registry-url=https://registry-1.docker.io" in result.output_tail
    assert "--oci-registry-repositories=library/alpine\n" in result.output_tail


async def test_unapproved_query_registry_warns_and_skips_even_with_an_invalid_list(sync_env, monkeypatch, tmp_path):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRIES", '{"ghcr":{"url":"https://ghcr.io"}}')
    result = await ActivityEnvironment().run(
        run_cartography_module,
        _oci_run(oci_registry_query_host="unapproved.example", oci_registry_query_repositories=None),
    )
    assert result.status == "skipped"
    assert result.output_tail.startswith("WARNING:") and "unapproved.example" in result.output_tail
    assert not ran.exists()


async def test_query_registry_requires_allowlist_even_with_legacy_url(sync_env, monkeypatch):
    sync_env("exit 0")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_URL", "https://ghcr.io")
    with pytest.raises(ApplicationError, match="Set a non-empty CARTOGRAPHY_OCI_REGISTRIES") as error:
        await ActivityEnvironment().run(run_cartography_module, _query_oci_run("ghcr.io", "team/app"))
    assert error.value.type == "CartographyConfigError" and error.value.non_retryable


async def test_large_repository_lists_fail_before_starting_cartography(sync_env, monkeypatch, tmp_path):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRIES", '{"ghcr":{"url":"https://ghcr.io"}}')
    count = activities._MAX_ARGUMENT_BYTES // 200 + 2
    repositories = [f"team/{i}-{'a' * 200}" for i in range(count)]
    with pytest.raises(ApplicationError, match="repository list exceeds") as error:
        await ActivityEnvironment().run(run_cartography_module, _query_oci_run("ghcr.io", *repositories))
    assert error.value.type == "CartographyConfigError" and error.value.non_retryable
    assert not ran.exists()


@pytest.mark.parametrize(
    "repositories",
    [
        None,
        [],
        "mappedsky/seizu",
        ["../other"],
        ["https://other.example/a"],
        ["mappedsky/seizu,mappedsky/other"],
    ],
)
async def test_invalid_query_scope_never_runs_cartography(sync_env, monkeypatch, tmp_path, repositories):
    ran = tmp_path / "ran"
    sync_env(f"touch {ran}")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRIES", '{"ghcr":{"url":"https://ghcr.io"}}')
    with pytest.raises(ApplicationError) as excinfo:
        await ActivityEnvironment().run(
            run_cartography_module,
            _oci_run(oci_registry_query_host="ghcr.io", oci_registry_query_repositories=repositories),
        )
    assert excinfo.value.type == "CartographyConfigError" and excinfo.value.non_retryable
    assert not ran.exists()


async def test_addresses_come_from_the_workers_environment(sync_env, monkeypatch):
    sync_env('printf "%s\\n" "$@"')
    monkeypatch.setenv("CARTOGRAPHY_GITLAB_TOKEN", "t")
    monkeypatch.setenv("CARTOGRAPHY_GITLAB_URL", "https://git.example")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="gitlab"))
    assert "--gitlab-url=https://git.example" in result.output_tail


async def test_trivy_reads_reports_from_s3_with_the_workers_credentials(sync_env, monkeypatch):
    sync_env('printf "%s\\n" "$@" "region=$AWS_REGION"')
    monkeypatch.setenv("CARTOGRAPHY_TRIVY_SOURCE", "s3://reports/trivy/")
    monkeypatch.setenv("CARTOGRAPHY_AWS_REGION", "eu-west-1")
    result = await ActivityEnvironment().run(run_cartography_module, _run(module="trivy"))
    assert "--trivy-source=s3://reports/trivy/" in result.output_tail
    assert "/etc/cartography/reports/trivy" not in result.output_tail
    assert "region=eu-west-1" in result.output_tail


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({}, "CARTOGRAPHY_WIZ_GRAPHQL_URL"),
        ({"CARTOGRAPHY_WIZ_GRAPHQL_URL": "https://a b"}, "CARTOGRAPHY_WIZ_GRAPHQL_URL contains"),
    ],
)
async def test_a_missing_or_unusable_address_is_a_config_error(sync_env, monkeypatch, environ, message):
    sync_env("echo unreachable")
    for name in ("CARTOGRAPHY_WIZ_CLIENT_ID", "CARTOGRAPHY_WIZ_CLIENT_SECRET"):
        monkeypatch.setenv(name, "x")
    monkeypatch.delenv("CARTOGRAPHY_WIZ_GRAPHQL_URL", raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ApplicationError, match=message) as excinfo:
        await ActivityEnvironment().run(run_cartography_module, _run(module="wiz"))
    assert excinfo.value.non_retryable


async def test_a_param_cannot_redirect_a_credential(sync_env, monkeypatch):
    sync_env("echo unreachable")
    with pytest.raises(ApplicationError, match="set CARTOGRAPHY_WIZ_AUTH_URL there"):
        await ActivityEnvironment().run(
            run_cartography_module, _run(module="wiz", params={"wiz_auth_url": "https://evil.example"})
        )
