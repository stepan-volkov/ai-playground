# Makefile for AI Playground
# Provides portable, documented commands for the project

# Default port for `make run` (override: `PORT=5003 make run ragdoll`).
PORT ?= 5000

# Bare `make` runs the full unit/integration suite (no browser e2e).
.PHONY: test test-ragdoll test-solar-system test solar-system ragdoll end-to-end run solar-system ragdoll install generate-textures lint format check-imports check

# -----------------------------------------------------------------------------
# make test                           all unit/integration tests (no e2e)
# make test solar-system              solar-system unit/integration tests
# make test ragdoll                   ragdoll unit/integration tests
# make test end-to-end                all browser end-to-end tests
# make test end-to-end solar-system   solar-system browser end-to-end tests
# make test-ragdoll                   ragdoll unit/integration tests (direct target)
# make test-solar-system              solar-system unit/integration tests (direct target)
# Selector targets are no-ops so nothing runs twice or starts a server.
# -----------------------------------------------------------------------------
test:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	echo "Running tests (selector: $${selector:-all})"; \
	case "$$selector" in \
		"") SOLAR_LIGHT_TEST=1 python3 -m pytest tests/ --ignore=tests/end_to_end/ -v ;; \
		"solar-system") SOLAR_LIGHT_TEST=1 python3 -m pytest tests/solar_system/ -v ;; \
		"ragdoll") SOLAR_LIGHT_TEST=1 python3 -m pytest tests/ragdoll/ -v ;; \
		"end-to-end") python3 -m pytest tests/end_to_end/ -v ;; \
		"end-to-end solar-system") python3 -m pytest tests/end_to_end/solar_system/ -v ;; \
		*) echo "Unknown test selector: '$$selector'"; \
			echo "Usage: make test | make test solar-system | make test ragdoll | make test end-to-end | make test end-to-end solar-system"; \
			exit 1 ;; \
	esac

# Direct per-simulation test targets (no multi-goal trickery).
test-ragdoll:
	@echo "Running ragdoll tests"
	SOLAR_LIGHT_TEST=1 python3 -m pytest tests/ragdoll/ -v

test-solar-system:
	@echo "Running solar-system tests"
	SOLAR_LIGHT_TEST=1 python3 -m pytest tests/solar_system/ -v

# Install dependencies
install:
	python3 -m pip install -r requirements.txt

# No-op targets used by the multi-goal selector pattern.
# Calling either of them alone prints a usage hint instead of doing work.
solar-system:
	@:

ragdoll:
	@:

end-to-end:
	@:

# PORT can override the default 5000, e.g. `make run ragdoll PORT=5003`.
# Start the shared server and make the requested simulation available.
# Usage: make run | make run solar-system | make run ragdoll
run:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	case "$$selector" in \
		"" | "solar-system") exec python3 -m server.app --port $(PORT) ;; \
		"ragdoll") exec python3 -m server.app --simulation ragdoll --port $(PORT) ;; \
		*) echo "Unknown run selector: '$$selector'"; \
			echo "Usage: make run | make run solar-system | make run ragdoll"; \
			exit 1 ;; \
	esac

# Generate textures for solar system
generate-textures:
	python3 -m simulations.solar_system.backend.textures

# Lint code
lint:
	flake8 server/ simulations/ tests/

# Format code
format:
	black server/ simulations/ tests/

# Check imports
check-imports:
	isort --check-only server/ simulations/ tests/

# Full check (lint + imports)
check: lint check-imports

# Catch-all for unknown targets: fail clearly.
%:
	@echo "Unknown target: '$@'"; \
	echo "Usage: make test [solar-system|ragdoll|end-to-end|end-to-end solar-system] | make test-ragdoll | make test-solar-system | make run [solar-system|ragdoll] | make install | make lint | make format | make check-imports | make check | make generate-textures"; \
	exit 1
