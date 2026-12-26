# Makefile for AI Playground
# Provides portable, documented commands for the project

# Default port for `make run` (override: `PORT=5003 make run biodefense`).
PORT ?= 5000

# Use the project venv when present (e.g. the pre-existing `venv/` created on
# this machine); otherwise fall back to the system python3.
PYTHON ?= $(shell if [ -x venv/bin/python ]; then echo venv/bin/python; else echo python3; fi)

# Bare `make` runs the full unit/integration suite (no browser e2e).
.PHONY: test test-biodefense test-ragdoll test-solar-system test solar-system ragdoll biodefense end-to-end run solar-system ragdoll biodefense install generate-textures lint format check-imports check

# -----------------------------------------------------------------------------
# make test                           all unit/integration tests (no e2e)
# make test solar-system              solar-system unit/integration tests
# make test ragdoll                   ragdoll unit/integration tests
# make test biodefense                biodefense unit/integration tests
# make test end-to-end                all browser end-to-end tests
# make test end-to-end solar-system   solar-system browser end-to-end tests
# make test end-to-end biodefense     biodefense browser end-to-end tests
# make test-ragdoll                   ragdoll unit/integration tests (direct target)
# make test-solar-system              solar-system unit/integration tests (direct target)
# make test-biodefense                biodefense unit/integration tests (direct target)
# Selector targets are no-ops so nothing runs twice or starts a server.
# -----------------------------------------------------------------------------
test:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	echo "Running tests (selector: $${selector:-all})"; \
	case "$$selector" in \
		"") $(PYTHON) scripts/run_tests.py all ;; \
		"solar-system") $(PYTHON) scripts/run_tests.py solar-system ;; \
		"ragdoll") $(PYTHON) scripts/run_tests.py ragdoll ;; \
		"biodefense") $(PYTHON) scripts/run_tests.py biodefense ;; \
		"end-to-end") $(PYTHON) -m pytest tests/end_to_end/ -v ;; \
		"end-to-end solar-system") $(PYTHON) -m pytest tests/end_to_end/solar_system/ -v ;; \
		"end-to-end biodefense") $(PYTHON) -m pytest tests/end_to_end/biodefense/ -v ;; \
		*) echo "Unknown test selector: '$$selector'"; \
			echo "Usage: make test | make test solar-system | make test ragdoll | make test biodefense | make test end-to-end | make test end-to-end solar-system | make test end-to-end biodefense"; \
			exit 1 ;; \
	esac

# Direct per-simulation test targets (no multi-goal trickery).
test-ragdoll:
	@echo "Running ragdoll tests"
	$(PYTHON) scripts/run_tests.py ragdoll

test-solar-system:
	@echo "Running solar-system tests"
	$(PYTHON) scripts/run_tests.py solar-system

test-biodefense:
	@echo "Running biodefense tests"
	$(PYTHON) scripts/run_tests.py biodefense

# Install dependencies
install:
	$(PYTHON) -m pip install -r requirements.txt

# No-op targets used by the multi-goal selector pattern.
# Calling either of them alone prints a usage hint instead of doing work.
solar-system:
	@:

ragdoll:
	@:

biodefense:
	@:

end-to-end:
	@:

# PORT can override the default 5000, e.g. `make run ragdoll PORT=5003`.
# Start the shared server and make the requested simulation available.
# Usage: make run | make run solar-system | make run ragdoll | make run biodefense
run:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	case "$$selector" in \
		"" | "solar-system") exec $(PYTHON) -m server.app --port $(PORT) ;; \
		"ragdoll") exec $(PYTHON) -m server.app --simulation ragdoll --port $(PORT) ;; \
		"biodefense") exec $(PYTHON) -m server.app --simulation biodefense --port $(PORT) ;; \
		*) echo "Unknown run selector: '$$selector'"; \
			echo "Usage: make run | make run solar-system | make run ragdoll | make run biodefense"; \
			exit 1 ;; \
	esac

# Generate textures for solar system
generate-textures:
	$(PYTHON) -m simulations.solar_system.backend.textures

# Lint code
lint:
	$(PYTHON) -m flake8 server/ simulations/ tests/

# Format code
format:
	$(PYTHON) -m black server/ simulations/ tests/

# Check imports
check-imports:
	$(PYTHON) -m isort --check-only server/ simulations/ tests/

# Full check (lint + imports)
check: lint check-imports

# Catch-all for unknown targets: fail clearly.
%:
	@echo "Unknown target: '$@'"; \
	echo "Usage: make test [solar-system|ragdoll|biodefense|end-to-end|end-to-end solar-system|end-to-end biodefense] | make test-biodefense | make test-ragdoll | make test-solar-system | make run [solar-system|ragdoll|biodefense] | make install | make lint | make format | make check-imports | make check | make generate-textures"; \
	exit 1
