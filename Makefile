# Makefile for Solar System simulation

.PHONY: install run solar-simulation test coverage

# Install dependencies
install:
	cd solar_system && venv/bin/pip install -r ../requirements.txt

# Run the simulation
run: solar-simulation

solar-simulation:
	cd solar_system && venv/bin/python backend.py

# Run tests with coverage
test:
	cd solar_system && venv/bin/pytest ../tests/test_backend_new.py
	cd solar_system && venv/bin/pytest ../tests/test_backend_full.py --cov=backend --cov-report=term-missing
	cd solar_system && venv/bin/pytest ../tests/e2e_verify_simple.py

# Run tests with detailed coverage report
coverage:
	cd solar_system && venv/bin/coverage run -m pytest ../tests/test_backend_full.py
	cd solar_system && venv/bin/coverage report -m
