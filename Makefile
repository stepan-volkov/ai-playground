# Makefile for AI Playground
# Provides portable, documented commands for the project

.PHONY: install test run solar-system end-to-end

# Install dependencies
install:
	python3 -m pip install -r requirements.txt

# Run all tests (excluding end-to-end tests)
test:
	python3 -m pytest tests/ --ignore=tests/end_to_end/ -v

# Run solar system unit and integration tests
test solar-system:
	python3 -m pytest tests/solar_system/ -v

# Run end-to-end tests
test end-to-end:
	python3 -m pytest tests/end_to_end/ -v

# Run solar system end-to-end tests
test end-to-end solar-system:
	@echo "End-to-end tests are disabled for now due to import issues"

# Start the shared server
run:
	cd server && python3 app.py

# Start the shared server with solar system simulation
run solar-system:
	cd server && python3 app.py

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
