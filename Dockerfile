# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

# Runs cartography modules for Seizu: the upstream cartography image plus a small
# Temporal activity worker. Every input is pinned: both images by digest, Python
# packages by hash from uv.lock.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

# The release seizu-cartography-worker-plugin is for. Upgrading it: README.md.
FROM ghcr.io/cartography-cncf/cartography:0.146.0@sha256:1ca56ec5fad0584b4d40fcbf13bd8b8361004b8cc533d90f7d7e16ce50f17b57

USER root
# Give every path-valued registry option a stable container path. The three
# permission maps ship with Cartography; report inputs and custom analysis jobs
# are operator-mounted below these empty directories.
RUN set -eu; \
    CARTOGRAPHY_DATA_DIR="$(find /var/cartography/.local/share/uv/tools/cartography -type d -path '*/site-packages/cartography/data' -print -quit)"; \
    install -d -m 0755 /opt/seizu /opt/seizu/seizu_cartography_worker; \
    install -d -m 0755 /var/cartography/.oci /etc/cartography/analysis \
        /etc/cartography/reports/aibom \
        /etc/cartography/reports/bbot \
        /etc/cartography/reports/docker-scout \
        /etc/cartography/reports/onepassword \
        /etc/cartography/reports/semgrep \
        /etc/cartography/reports/syft \
        /etc/cartography/reports/trivy \
        /etc/cartography/reports/trufflehog \
        /etc/cartography/reports/zizmor; \
    install -m 0644 "$CARTOGRAPHY_DATA_DIR/permission_relationships.yaml" /etc/cartography/permission_relationships.yaml; \
    install -m 0644 "$CARTOGRAPHY_DATA_DIR/azure_permission_relationships.yaml" /etc/cartography/azure_permission_relationships.yaml; \
    install -m 0644 "$CARTOGRAPHY_DATA_DIR/gcp_permission_relationships.yaml" /etc/cartography/gcp_permission_relationships.yaml

# The worker's own dependencies, wheels only, into the image's Python. cartography
# keeps its own environment and is only ever run as a command.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv-build \
    --mount=type=bind,source=pyproject.toml,target=/build/pyproject.toml \
    --mount=type=bind,source=uv.lock,target=/build/uv.lock \
    --mount=type=tmpfs,target=/tmp \
    uv-build export --project /build --python "$(command -v python)" --frozen --no-dev \
        --no-emit-project --format requirements-txt --output-file /tmp/requirements.txt \
 && uv-build pip install --python "$(command -v python)" --system --no-cache \
        --require-hashes --no-deps --only-binary :all: --compile-bytecode \
        --requirement /tmp/requirements.txt

COPY --chmod=0644 seizu_cartography_worker/*.py /opt/seizu/seizu_cartography_worker/
ARG WORKER_VERSION=dev
RUN printf '%s\n' "$WORKER_VERSION" > /opt/seizu/seizu_cartography_worker/_version
LABEL org.opencontainers.image.version="$WORKER_VERSION"
ENV PYTHONPATH=/opt/seizu \
    PYTHONDONTWRITEBYTECODE=1

USER 10001
# Fails the build when the plugin's modules and options are not this cartography's.
RUN python -m seizu_cartography_worker_plugin.contract_check \
 && python -c "import seizu_cartography_worker.worker"
ENTRYPOINT []
CMD ["python", "-m", "seizu_cartography_worker.worker"]
