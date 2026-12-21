IMAGE ?= seizu-cartography-worker:dev

.PHONY: sync test lint docs build check

sync:
	uv sync --frozen

test: sync
	uv run --frozen --no-sync pytest

lint: sync
	uv run --frozen --no-sync pre-commit run --all-files

# docs/modules.md, from the registry.
docs: sync
	uv run --frozen --no-sync python scripts/generate_module_docs.py

build:
	docker buildx build --load --tag $(IMAGE) .

check: sync build
	scripts/check-image.sh $(IMAGE)
