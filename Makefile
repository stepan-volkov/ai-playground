# Makefile for AI Playground
# Provides portable, documented commands for the project

# Bare `make` runs the full unit/integration suite (no browser e2e).
.PHONY: test test solar-system end-to-end run solar-system install generate-textures lint format check-imports check

# -----------------------------------------------------------------------------
# make test                           all unit/integration tests (no e2e)
# make test solar-system              solar-system unit/integration tests
# make test end-to-end                all browser end-to-end tests
# make test end-to-end solar-system   solar-system browser end-to-end tests
# Selector targets are no-ops so nothing runs twice or starts a server.
# -----------------------------------------------------------------------------
test:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	echo "Running tests (selector: $${selector:-all})"; \
	case "$$selector" in \
		"") SOLAR_LIGHT_TEST=1 python3 -m pytest tests/ --ignore=tests/end_to_end/ -v ;; \
		"solar-system") SOLAR_LIGHT_TEST=1 python3 -m pytest tests/solar_system/ -v ;; \
		"end-to-end") python3 -m pytest tests/end_to_end/ -v ;; \
		"end-to-end solar-system") python3 -m pytest tests/end_to_end/solar_system/ -v ;; \
		*) echo "Unknown test selector: '$$selector'"; \
			echo "Usage: make test | make test solar-system | make test end-to-end | make test end-to-end solar-system"; \
			exit 1 ;; \
	esac

# Install dependencies
install:
	python3 -m pip install -r requirements.txt

# No-op targets used by the multi-goal selector pattern.
# Calling either of them alone prints a usage hint instead of doing work.
solar-system:
	@:

end-to-end:
	@:

# Start the shared server and make the requested simulation available.
# Usage: make run | make run solar-system
run:
	@selector="$(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))"; \
	case "$$selector" in \
		"" | "solar-system") exec python3 -m server.app ;; \
		*) echo "Unknown run selector: '$$selector'"; \
			echo "Usage: make run | make run solar-system"; \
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
	echo "Usage: make test [solar-system|end-to-end|end-to-end solar-system] | make run [solar-system] | make install | make lint | make format | make check-imports | make check | make generate-textures"; \
	exit 1
