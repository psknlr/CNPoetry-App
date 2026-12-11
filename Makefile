# 推敲 Tuiqiao: common tasks.  `make` alone lists them.
PYTHON ?= python3
TUIQIAO = $(PYTHON) -m tuiqiao

.DEFAULT_GOAL := help
.PHONY: help install bootstrap test lint typecheck check smoke bench serve mcp clean

help:  ## list the targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

install:  ## editable install with the Claude SDK and the dev tools
	$(PYTHON) -m pip install -e ".[claude,dev]"

bootstrap:  ## fetch the corpus submodule, then build the corpus and indexes (about a minute)
	git submodule update --init
	$(TUIQIAO) bootstrap

test:  ## run the test suite
	$(PYTHON) -m pytest

lint:  ## ruff
	$(PYTHON) -m ruff check .

typecheck:  ## mypy
	$(PYTHON) -m mypy

check: lint typecheck test  ## lint, type-check and test

smoke:  ## four compositions on the offline backend (what CI runs)
	$(TUIQIAO) bench --suite smoke --backend local

bench:  ## offline core suite plus the analyzer and retrieval suites; reports go to runs/
	$(TUIQIAO) bench --suite core --backend local --out runs/bench-core.json
	$(TUIQIAO) bench --suite analyzer --out runs/bench-analyzer.json
	$(TUIQIAO) bench --suite retrieval --out runs/bench-retrieval.json

serve:  ## the studio and HTTP API on http://127.0.0.1:8765
	$(TUIQIAO) serve

mcp:  ## the MCP server on stdio
	$(TUIQIAO) mcp

clean:  ## remove build output and tool caches (the corpus and index cache stay)
	rm -rf build dist *.egg-info .pytest_cache .mypy_cache .ruff_cache
	find . -path ./vendor -prune -o -name __pycache__ -type d -exec rm -rf {} +
