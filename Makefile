# Local checks. Same as "python ci/local.py TARGET"; on Windows use .\make.ps1 TARGET
PYTHON ?= python3
TARGETS = setup lint typecheck test test-unit test-integration test-e2e test-security build ci-local ci-full setup-browser clean

.PHONY: $(TARGETS)
$(TARGETS):
	$(PYTHON) ci/local.py $@
