"""Resolve an OCI registry selection using operator-owned worker settings."""

import json
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

_CONFIG = "CARTOGRAPHY_OCI_REGISTRIES"
_URL = "CARTOGRAPHY_OCI_REGISTRY_URL"
_PASSWORD_ENV = "CARTOGRAPHY_OCI_REGISTRY_PASSWORD"  # noqa: S105 - environment variable name
_SELECTOR = "oci_registry_id"
_QUERY_REPOSITORIES = "oci_registry_query_repositories"
_REPOSITORY_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REPOSITORY = re.compile(rf"{_REPOSITORY_COMPONENT}(?:/{_REPOSITORY_COMPONENT})*")


def resolve_oci_registry(
    params: dict[str, object], environ: Mapping[str, str]
) -> tuple[dict[str, object], Mapping[str, str]]:
    """Return the CLI parameters and environment for one registry run."""
    raw = environ.get(_CONFIG, "").strip()
    try:
        profiles = json.loads(raw) if raw else {}
    except ValueError:
        raise ValueError(f"{_CONFIG} must be a JSON object keyed by registry ID") from None
    if not isinstance(profiles, dict):
        raise ValueError(f"{_CONFIG} must be a JSON object keyed by registry ID")
    if not profiles and _SELECTOR not in params:
        return params, environ

    selection = params.get(_SELECTOR)
    if not isinstance(selection, str) or selection not in profiles:
        raise ValueError("Choose a configured OCI registry on this worker")
    if params.keys() - {_SELECTOR, _QUERY_REPOSITORIES}:
        raise ValueError("A named OCI registry run accepts only its ID and an authorized repository query result")

    # The upstream CLI cleans inventory by registry host. Keep one inventory
    # source per host.
    urls = {}
    hosts = set()
    credentials = set()
    for profile_id, profile in profiles.items():
        url, host = _registry_url(profile_id, profile)
        if host in hosts:
            raise ValueError(f"{_CONFIG} must contain one profile per registry host")
        hosts.add(host)
        urls[profile_id] = url
        if profile.get("authenticated") is True:
            prefix = _credential_prefix(profile_id)
            if prefix in credentials:
                raise ValueError(f"{_CONFIG} authenticated profiles must use distinct credential prefixes")
            credentials.add(prefix)
    selected_url = urls[selection]
    selected = profiles[selection]
    if selected.keys() - {"url", "repositories", "repositories_from_query", "authenticated"}:
        raise ValueError(f"{_CONFIG} profile '{selection}' contains an unknown field")

    cli_params = _repository_params(selection, selected, params)

    run_env = dict(environ)
    run_env[_URL] = selected_url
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
        cli_params["oci_registry_username"] = username
        run_env[_PASSWORD_ENV] = password
    return cli_params, run_env


def _credential_prefix(profile_id: str) -> str:
    name = profile_id.upper().replace("-", "_")
    if not re.fullmatch(r"[A-Z0-9_]+", name):
        raise ValueError(f"{_CONFIG} profile '{profile_id}' has an invalid credential prefix")
    return f"CARTOGRAPHY_OCI_REGISTRY_{name}"


def _repository_params(
    selection: str, profile: Mapping[str, object], params: Mapping[str, object]
) -> dict[str, object]:
    from_query = profile.get("repositories_from_query", False)
    if not isinstance(from_query, bool) or (from_query and "repositories" in profile):
        raise ValueError(f"OCI registry '{selection}' must configure one repository source")
    if not from_query and _QUERY_REPOSITORIES in params:
        raise ValueError(f"OCI registry '{selection}' does not allow repositories from a query")
    if not from_query and "repositories" not in profile:
        return {}
    repositories = params.get(_QUERY_REPOSITORIES) if from_query else profile["repositories"]
    if (
        not isinstance(repositories, list)
        or not repositories
        or any(not isinstance(repo, str) or not _REPOSITORY.fullmatch(repo) for repo in repositories)
    ):
        raise ValueError(f"OCI registry '{selection}' requires a non-empty list of repository names")
    return {"oci_registry_repositories": ",".join(dict.fromkeys(repositories))}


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
