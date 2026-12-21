"""What the Dockerfile, the package versions and the plugin must agree on."""

import pathlib
import re
import tomllib

from seizu_cartography_worker_plugin.registry import CARTOGRAPHY_VERSION, MODULE_REGISTRY

from seizu_cartography_worker import __version__
from seizu_cartography_worker.activities import PLUGIN_VERSION

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_DOCKERFILE = (_ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_everything_names_one_cartography_release():
    assert f"FROM ghcr.io/cartography-cncf/cartography:{CARTOGRAPHY_VERSION}@sha256:" in _DOCKERFILE
    release = re.escape(CARTOGRAPHY_VERSION) + r"(\.\d+)?"
    assert re.fullmatch(release, __version__)
    assert re.fullmatch(release, PLUGIN_VERSION)


def test_one_worker_version():
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__
    assert f"seizu-cartography-worker-plugin=={PLUGIN_VERSION}" in pyproject["project"]["dependencies"]


def test_every_fixed_report_directory_is_created():
    for spec in MODULE_REGISTRY.values():
        for token in spec.fixed_argv:
            flag, _, path = token.partition("=")
            if flag.endswith("-source"):
                assert path in _DOCKERFILE, path
