"""The Temporal activity that runs one cartography module as a subprocess.

It runs only what a compatible version of ``seizu-cartography-worker-plugin`` sent
(``compatibility``), so a saved run never does something else than it did there.

Security posture: argv is rebuilt here from the registry after re-validating the
payload's ``module`` + ``params`` (Temporal payloads cross the network — never trust a pre-built
command), the operator allowlist (``CARTOGRAPHY_ENABLED_MODULES``) is
re-enforced on this credential-bearing worker, the subprocess is exec'd from
an argv list (no shell), and its environment is scrubbed down to a minimal
base plus the env vars the module's registry entry declares.

Concurrency: overlapping runs of the same module race on cartography's update
tags and can delete each other's data — serialization is enforced upstream by
the cartography_module child workflow's fixed workflow ID (one open workflow
per module), so this activity only ever runs one-at-a-time per module.
"""

import asyncio
import contextlib
import errno
import logging
import os
import re
import signal
import time
from collections.abc import Mapping

from seizu_cartography_worker_plugin.payloads import (
    CONFIG_ERROR,
    MODULE_FAILED,
    RUN_MODULE_ACTIVITY,
    VERSION_MISMATCH,
    CartographyModuleActivityInput,
    CartographyModuleResult,
)
from seizu_cartography_worker_plugin.registry import (
    MODULE_REGISTRY,
    module_address_argv,
    module_enabled,
    module_env,
    parse_enabled_modules,
    validate_module_params,
)
from seizu_cartography_worker_plugin.registry import build_module_argv as _build_registry_argv
from temporalio import activity
from temporalio.exceptions import ApplicationError

from seizu_cartography_worker.compatibility import LEGACY_OCI_REGISTRY_PLUGIN_VERSIONS, accepted_versions
from seizu_cartography_worker.oci_registries import (
    OCI_REGISTRY_USERNAME_ENV,
    OCI_REGISTRY_USERNAME_PARAM,
    UnapprovedOCIRegistryError,
    resolve_oci_registry,
)

logger = logging.getLogger(__name__)

# Baseline process env plus Cartography-specific worker settings that upstream
# libraries require under conventional names.
_BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
_GLOBAL_ENV_MAPPINGS = (
    ("CARTOGRAPHY_STATSD_ENABLED", "STATSD_ENABLED"),
    ("CARTOGRAPHY_STATSD_HOST", "STATSD_HOST"),
)
_HEARTBEAT_INTERVAL_SECONDS = 30.0
_TERMINATE_GRACE_SECONDS = 10.0
_OUTPUT_TAIL_MAX_BYTES = 16 * 1024
_FAILURE_EXCERPT_MAX_CHARS = 2048
# Linux allows at most 32 pages per argument, including the terminating NUL.
_MAX_ARGUMENT_BYTES = 32 * os.sysconf("SC_PAGE_SIZE")


def _subprocess_env(module: str, params: dict[str, object], environ: Mapping[str, str]) -> dict[str, str]:
    """Build a scrubbed env, translating only registry-declared SDK names.

    The run's params decide which credentials are declared: an alternate
    authentication requires its own and drops those it replaces.
    """
    spec = MODULE_REGISTRY[module]
    required_env, optional_env = module_env(module, params)
    env: dict[str, str] = {}
    for name in _BASE_ENV:
        value = environ.get(name)
        if value is not None:
            env[name] = value

    for worker_name, subprocess_name in _GLOBAL_ENV_MAPPINGS:
        value = environ.get(worker_name)
        if value is not None:
            env[subprocess_name] = value

    aliases = dict(spec.env_aliases)
    mappings = dict(spec.env_mappings)

    def _resolve(worker_name: str) -> tuple[str | None, str | None]:
        for candidate in (worker_name, *aliases.get(worker_name, ())):
            value = environ.get(candidate)
            if value:
                return value, candidate
        return None, None

    missing: list[str] = []
    for worker_name in (*optional_env, *required_env):
        value, source_name = _resolve(worker_name)
        if value is None:
            if worker_name in required_env:
                missing.append(worker_name)
            continue
        if source_name != worker_name:
            logger.warning(
                "%s is deprecated for Cartography; use %s",
                source_name,
                worker_name,
            )
        env[mappings.get(worker_name, worker_name)] = value

    if missing:
        raise ApplicationError(
            f"cartography module '{module}' requires env vars not set on the sync worker: {missing}",
            type=CONFIG_ERROR,
            non_retryable=True,
        )
    password = environ.get("CARTOGRAPHY_NEO4J_PASSWORD")
    if password:
        env["NEO4J_PASSWORD"] = password
    return env


def _enabled_modules() -> list[str]:
    return parse_enabled_modules(os.environ.get("CARTOGRAPHY_ENABLED_MODULES"))


def _check_module_enabled(module: str) -> None:
    """Enforce the operator allowlist; a payload may name any module."""
    if not module_enabled(module, _enabled_modules()):
        raise ApplicationError(
            f"cartography module '{module}' is not in this worker's CARTOGRAPHY_ENABLED_MODULES allowlist",
            type=CONFIG_ERROR,
            non_retryable=True,
        )


def _check_version(sender: str) -> None:
    accepted = accepted_versions()
    if sender not in accepted:
        raise ApplicationError(
            f"not run: Seizu has seizu-cartography-worker-plugin {sender or '(no version sent)'}, and this cartography"
            f" worker runs syncs from {', '.join(accepted)}. Upgrade whichever is older",
            type=VERSION_MISMATCH,
            non_retryable=True,
        )


def _build_argv(module: str, params: dict[str, object], environ: Mapping[str, str]) -> list[str]:
    neo4j_uri = environ.get("CARTOGRAPHY_NEO4J_URI")
    if not neo4j_uri:
        raise ApplicationError(
            "CARTOGRAPHY_NEO4J_URI is not set on the sync worker",
            type=CONFIG_ERROR,
            non_retryable=True,
        )
    argv = [
        environ.get("CARTOGRAPHY_BIN", "cartography"),
        f"--neo4j-uri={neo4j_uri}",
    ]
    neo4j_user = environ.get("CARTOGRAPHY_NEO4J_USER")
    if neo4j_user:
        # The password rides only in the subprocess env, never in argv.
        argv.append(f"--neo4j-user={neo4j_user}")
        argv.append("--neo4j-password-env-var=NEO4J_PASSWORD")
    try:
        if (
            module == "oci_registry"
            and (username := environ.get(OCI_REGISTRY_USERNAME_ENV))
            and any(flag.name == OCI_REGISTRY_USERNAME_PARAM for flag in MODULE_REGISTRY[module].flags)
        ):
            # The worker's pinned registry predates operator-owned OCI usernames.
            params = {**params, OCI_REGISTRY_USERNAME_PARAM: username}
        argv.extend(_build_registry_argv(module, params))
        argv.extend(module_address_argv(module, environ))
    except ValueError as exc:
        raise ApplicationError(str(exc), type=CONFIG_ERROR, non_retryable=True) from None
    return argv


class _TailBuffer:
    """Keeps the last ``limit`` bytes written to it."""

    def __init__(self, limit: int = _OUTPUT_TAIL_MAX_BYTES) -> None:
        self._limit = limit
        self._data = bytearray()

    def write(self, chunk: bytes) -> None:
        self._data.extend(chunk)
        if len(self._data) > self._limit:
            del self._data[: len(self._data) - self._limit]

    def text(self) -> str:
        return self._data.decode("utf-8", errors="replace")


# Pathologically long unterminated output lines are flushed at this size.
_LOG_LINE_MAX_BYTES = 8 * 1024
_LOG_TRACEBACK_MAX_BYTES = 16 * 1024
_TRACEBACK_HEADER = b"Traceback (most recent call last):"
_GROUP_TRACEBACK_HEADER = b"+ Exception Group Traceback (most recent call last):"
_EXCEPTION_CHAIN = (
    b"The above exception was the direct cause of the following exception:",
    b"During handling of the above exception, another exception occurred:",
)
_EXCEPTION_SUMMARY = re.compile(rb"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:: .*)?")
_SUBPROCESS_LOG_LEVELS = {
    b"DEBUG": logging.DEBUG,
    b"INFO": logging.INFO,
    b"WARNING": logging.WARNING,
    b"ERROR": logging.ERROR,
    b"CRITICAL": logging.CRITICAL,
}


class _SubprocessLog:
    """Mirror a single subprocess, collecting Python traceback lines together."""

    def __init__(self, module: str) -> None:
        self._module = module
        self._traceback = bytearray()
        self._expects_summary = False
        self._chained = False

    def _emit(self, raw: bytes | bytearray, level: int) -> None:
        text = raw.decode("utf-8", errors="replace").rstrip()
        if text:
            logger.log(level, "cartography[%s] %s", self._module, text, extra={"cartography_module": self._module})

    def flush(self) -> None:
        self._emit(self._traceback, logging.ERROR)
        self._traceback.clear()

    def _append(self, line: bytes) -> None:
        if len(self._traceback) + len(line) + 1 > _LOG_TRACEBACK_MAX_BYTES:
            self.flush()
        self._traceback.extend(line + b"\n")

    def line(self, line: bytes) -> None:
        line = line.removesuffix(b"\r")
        header = line.strip() in (_TRACEBACK_HEADER, _GROUP_TRACEBACK_HEADER)
        if self._traceback:
            if line in _EXCEPTION_CHAIN:
                self._chained = True
                self._append(line)
                return
            if not header:
                if not line.strip() or line.startswith((b" ", b"\t")):
                    self._append(line)
                    return
                if self._expects_summary and _EXCEPTION_SUMMARY.fullmatch(line):
                    self._expects_summary = False
                    self._append(line)
                    return
            if not (header and self._chained):
                self.flush()
        if header:
            self._expects_summary = line.strip() == _TRACEBACK_HEADER
            self._chained = False
            self._append(line)
        else:
            prefix, _, _ = line.partition(b":")
            self._emit(line, _SUBPROCESS_LOG_LEVELS.get(prefix, logging.INFO))


async def _drain(stream: asyncio.StreamReader, tail: _TailBuffer, module: str) -> None:
    """Capture the raw output tail and mirror log records for this run."""
    subprocess_log = _SubprocessLog(module)
    pending = b""
    try:
        while chunk := await stream.read(4096):
            tail.write(chunk)
            pending += chunk
            *lines, pending = pending.split(b"\n")
            for line in lines:
                subprocess_log.line(line)
            if len(pending) > _LOG_LINE_MAX_BYTES:
                subprocess_log.line(pending)
                pending = b""
    finally:
        if pending:
            subprocess_log.line(pending)
        subprocess_log.flush()


def _signal_group(process: asyncio.subprocess.Process, sig: signal.Signals) -> None:
    # The run leads its own process group, so its pid is the group's id.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, sig)


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Stop the run and everything it started.

    Its children too: one that outlived it would keep writing to the graph, and
    keep the output pipe open.
    """
    _signal_group(process, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=_TERMINATE_GRACE_SECONDS)
    except TimeoutError:
        pass
    _signal_group(process, signal.SIGKILL)
    await process.wait()


@activity.defn(name=RUN_MODULE_ACTIVITY)
async def run_cartography_module(run: CartographyModuleActivityInput) -> CartographyModuleResult:
    _check_version(run.plugin_version)
    params = run.params
    environ: Mapping[str, str] = os.environ
    if run.module == "oci_registry":
        _check_module_enabled(run.module)
        try:
            params, environ = resolve_oci_registry(
                params, environ, allow_legacy=run.plugin_version in LEGACY_OCI_REGISTRY_PLUGIN_VERSIONS
            )
        except UnapprovedOCIRegistryError as exc:
            logger.warning("%s", exc)
            return CartographyModuleResult(module=run.module, status="skipped", output_tail=f"WARNING: {exc}")
        except ValueError as exc:
            raise ApplicationError(str(exc), type=CONFIG_ERROR, non_retryable=True) from None
    errors = validate_module_params(run.module, params)
    if errors:
        raise ApplicationError("; ".join(errors), type=CONFIG_ERROR, non_retryable=True)
    if run.module != "oci_registry":
        _check_module_enabled(run.module)
    argv = _build_argv(run.module, params, environ)
    if any(
        argument.startswith("--oci-registry-repositories=") and len(os.fsencode(argument)) >= _MAX_ARGUMENT_BYTES
        for argument in argv
    ):
        raise ApplicationError(
            "The OCI repository list exceeds the Linux command-line argument limit",
            type=CONFIG_ERROR,
            non_retryable=True,
        )
    env = _subprocess_env(run.module, params, environ)

    async def _heartbeat_loop() -> None:
        # Time-based, not output-based: cartography can be silent for long
        # stretches while a large sync stays healthy.
        while True:
            activity.heartbeat(run.module)
            await asyncio.sleep(_HEARTBEAT_INTERVAL_SECONDS)

    heartbeat_task = asyncio.create_task(_heartbeat_loop())
    try:
        return await _run_subprocess(run, argv, env)
    finally:
        heartbeat_task.cancel()


async def _run_subprocess(
    run: CartographyModuleActivityInput, argv: list[str], env: dict[str, str]
) -> CartographyModuleResult:
    # Keep run context in the message so it is visible in log viewers.
    info = activity.info()
    run_context = f"module={run.module} workflow={info.workflow_id} attempt={info.attempt}"
    logged_argv = [
        "--oci-registry-username=[redacted]" if arg.startswith("--oci-registry-username=") else arg for arg in argv
    ]
    logger.info(
        "Starting cartography sync: %s timeout=%ss argv=%s",
        run_context,
        run.timeout_seconds,
        logged_argv,
        extra={"type": "AUDIT", "cartography_module": run.module, "argv": logged_argv},
    )
    started = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        if exc.errno != errno.E2BIG:
            raise
        raise ApplicationError(
            "The Cartography command and environment exceed the operating system's argument limits",
            type=CONFIG_ERROR,
            non_retryable=True,
        ) from None
    tail = _TailBuffer()
    if process.stdout is None:
        raise RuntimeError("the subprocess has no output pipe")
    drain_task = asyncio.create_task(_drain(process.stdout, tail, run.module))
    timed_out = False
    try:
        try:
            await asyncio.wait_for(process.wait(), timeout=run.timeout_seconds)
        except TimeoutError:
            timed_out = True
            await _terminate(process)
        await drain_task
    except asyncio.CancelledError:
        # Activity cancellation (or worker shutdown): don't orphan the sync.
        logger.warning("Cartography sync canceled, terminating subprocess: %s", run_context)
        await _terminate(process)
        raise
    finally:
        if not drain_task.done():
            drain_task.cancel()

    duration = time.monotonic() - started
    if timed_out:
        logger.error(
            "Cartography sync timed out: %s after=%ss",
            run_context,
            run.timeout_seconds,
            extra={"type": "AUDIT", "cartography_module": run.module},
        )
        raise ApplicationError(
            f"cartography {run.module} timed out after {run.timeout_seconds}s:"
            f" …{tail.text()[-_FAILURE_EXCERPT_MAX_CHARS:]}",
            type=MODULE_FAILED,
        )
    exit_code = process.returncode or 0
    if exit_code != 0:
        logger.error(
            "Cartography sync failed: %s exit_code=%s duration=%ss",
            run_context,
            exit_code,
            round(duration, 1),
            extra={"type": "AUDIT", "cartography_module": run.module},
        )
        raise ApplicationError(
            f"cartography {run.module} exited {exit_code}: …{tail.text()[-_FAILURE_EXCERPT_MAX_CHARS:]}",
            type=MODULE_FAILED,
        )
    logger.info(
        "Cartography sync completed: %s exit_code=0 duration=%ss",
        run_context,
        round(duration, 1),
        extra={"type": "AUDIT", "cartography_module": run.module, "duration_seconds": round(duration, 1)},
    )
    return CartographyModuleResult(
        module=run.module,
        status="completed",
        exit_code=exit_code,
        duration_seconds=duration,
        output_tail=tail.text(),
    )
