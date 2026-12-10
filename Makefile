.PHONY: check test dist core-smoke

PYTHON ?= python3

check:
	$(PYTHON) -m ruff check src tests scripts
	$(PYTHON) -m ruff format --check src tests scripts
	$(PYTHON) scripts/docs_check.py

test:
	$(PYTHON) scripts/check_install.py mcp

core-smoke:
	$(PYTHON) scripts/check_install.py core

dist:
	$(PYTHON) -m build
	$(PYTHON) -m twine check --strict dist/*.whl dist/*.tar.gz
	$(PYTHON) scripts/release_files.py manifest
