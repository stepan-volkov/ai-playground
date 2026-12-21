# Makefile for Solar System simulation

.PHONY: install run solar-simulation test

# Install dependencies
install:
	python -m venv venv
	venv/bin/pip install -r requirements.txt

# Run the simulation
run: solar-simulation

solar-simulation: main.py
	venv/bin/python main.py

# Run tests
test:
	venv/bin/pytest tests/

# Docker build and run

docker-build:
	@echo Building Docker image...
	docker build -t solar-system-simulator .


docker-run:
	@echo Running Docker container...
	docker run --rm -p 80:80 solar-system-simulator

