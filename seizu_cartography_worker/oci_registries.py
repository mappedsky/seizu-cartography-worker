"""Resolve an OCI registry selection using operator-owned worker settings."""

import json
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

_CONFIG = "CARTOGRAPHY_OCI_REGISTRIES"
_URL = "CARTOGRAPHY_OCI_REGISTRY_URL"
OCI_REGISTRY_USERNAME_ENV = "CARTOGRAPHY_OCI_REGISTRY_USERNAME"
OCI_REGISTRY_USERNAME_PARAM = "oci_registry_username"
_PASSWORD_ENV = "CARTOGRAPHY_OCI_REGISTRY_PASSWORD"  # noqa: S105 - environment variable name
_QUERY_HOST = "oci_registry_query_host"
_QUERY_REPOSITORIES = "oci_registry_query_repositories"
_HOST = re.compile(r"(?:[a-z0-9_.-]+|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?")
_REPOSITORY_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REPOSITORY = re.compile(rf"{_REPOSITORY_COMPONENT}(?:/{_REPOSITORY_COMPONENT})*")


class UnapprovedOCIRegistryError(Exception):
    """A query row whose host has no worker profile."""


def resolve_oci_registry(
    params: dict[str, object], environ: Mapping[str, str], *, allow_legacy: bool
) -> tuple[dict[str, object], Mapping[str, str]]:
    """Return the CLI parameters and environment for one registry run."""
    if OCI_REGISTRY_USERNAME_PARAM in params:
        raise ValueError("Remove oci_registry_username from the workflow and configure it in the worker Secret")
    raw = environ.get(_CONFIG, "").strip()
    try:
        profiles = json.loads(raw) if raw else {}
    except ValueError:
        raise ValueError(f"{_CONFIG} must be a JSON object keyed by registry ID") from None
    if not isinstance(profiles, dict):
        raise ValueError(f"{_CONFIG} must be a JSON object keyed by registry ID")
    if not profiles and _QUERY_HOST not in params and allow_legacy:
        has_username = bool(environ.get(OCI_REGISTRY_USERNAME_ENV))
        if has_username != bool(environ.get(_PASSWORD_ENV)):
            raise ValueError(
                f"Set both {OCI_REGISTRY_USERNAME_ENV} and {_PASSWORD_ENV} for OCI registry authentication"
            )
        if has_username:
            try:
                secure = urlsplit(environ.get(_URL, "")).scheme == "https"
            except ValueError:
                secure = False
            if not secure:
                raise ValueError(f"{_URL} requires HTTPS when authenticated")
        return params, environ
    if not profiles:
        raise ValueError(f"Set a non-empty {_CONFIG} allowlist for query-driven OCI inventory")

    if params.keys() != {_QUERY_HOST, _QUERY_REPOSITORIES}:
        raise ValueError("OCI inventory requires registry hosts and repository lists from a query input")
    if not (host := _host_key(params[_QUERY_HOST])):
        raise UnapprovedOCIRegistryError("Skipping OCI registry with an invalid hostname in the query output")

    # The upstream CLI cleans inventory by registry host. Keep one inventory
    # source per host.
    allowed = {}
    hosts = set()
    credentials = set()
    for profile_id, profile in profiles.items():
        url, endpoint = _registry_url(profile_id, profile)
        if endpoint in hosts:
            raise ValueError(f"{_CONFIG} must contain one profile per registry host")
        hosts.add(endpoint)
        if profile.keys() - {"url", "query_host", "authenticated"}:
            raise ValueError(f"{_CONFIG} profile '{profile_id}' contains an unknown field")
        query_host = _host_key(profile.get("query_host", urlsplit(url).netloc))
        if not query_host or query_host in allowed:
            raise ValueError(f"{_CONFIG} profile '{profile_id}' needs a unique, valid query hostname")
        allowed[query_host] = (profile_id, profile, url)
        if profile.get("authenticated") is True:
            prefix = _credential_prefix(profile_id)
            if prefix in credentials:
                raise ValueError(f"{_CONFIG} authenticated profiles must use distinct credential prefixes")
            credentials.add(prefix)
    if host not in allowed:
        raise UnapprovedOCIRegistryError(f"Skipping OCI registry '{host}' because it is not on the worker allowlist")

    selection, selected, selected_url = allowed[host]
    repositories = params[_QUERY_REPOSITORIES]
    if (
        not isinstance(repositories, list)
        or not repositories
        or any(not isinstance(repo, str) or not _REPOSITORY.fullmatch(repo) for repo in repositories)
    ):
        raise ValueError(f"OCI registry '{host}' requires one non-empty, unambiguous list of repository names")
    cli_params: dict[str, object] = {"oci_registry_repositories": ",".join(dict.fromkeys(repositories))}

    run_env = dict(environ)
    run_env[_URL] = selected_url
    run_env.pop(OCI_REGISTRY_USERNAME_ENV, None)
    run_env.pop(_PASSWORD_ENV, None)
    authenticated = selected.get("authenticated", False)
    if not isinstance(authenticated, bool):
        raise ValueError(f"OCI registry '{selection}' requires a boolean authenticated setting")
    if authenticated:
        if not selected_url.startswith("https://"):
            raise ValueError(f"OCI registry '{selection}' requires HTTPS when authenticated")
        prefix = _credential_prefix(selection)
        username = environ.get(f"{prefix}_USERNAME")
        password = environ.get(f"{prefix}_PASSWORD")
        if not username or not password:
            raise ValueError(f"OCI registry '{selection}' requires {prefix}_USERNAME and {prefix}_PASSWORD")
        run_env[OCI_REGISTRY_USERNAME_ENV] = username
        run_env[_PASSWORD_ENV] = password
    return cli_params, run_env


def _host_key(value: object) -> str | None:
    if isinstance(value, str):
        host = value.strip().lower().rstrip(".")
        if len(host) <= 260 and _HOST.fullmatch(host):
            return host
    return None


def _credential_prefix(profile_id: str) -> str:
    name = profile_id.upper().replace("-", "_")
    if not re.fullmatch(r"[A-Z0-9_]+", name):
        raise ValueError(f"{_CONFIG} profile '{profile_id}' has an invalid credential prefix")
    return f"CARTOGRAPHY_OCI_REGISTRY_{name}"


def _registry_url(profile_id: str, profile: object) -> tuple[str, tuple[str, int | None]]:
    if isinstance(profile, dict) and isinstance(url := profile.get("url"), str):
        try:
            parsed = urlsplit(url)
            if (
                parsed.scheme in ("https", "http")
                and parsed.hostname
                and parsed.username is None
                and parsed.path in ("", "/")
                and not parsed.query
                and not parsed.fragment
                and not any(char.isspace() or ord(char) < 32 or char in "\\?#" for char in url)
            ):
                port = parsed.port
                host = (parsed.hostname.rstrip("."), None if port in (None, 80, 443) else port)
                return f"{parsed.scheme}://{parsed.netloc}", host
        except ValueError:
            pass
    raise ValueError(f"{_CONFIG} profile '{profile_id}' requires a registry base URL")
