# Makefile for Solar System simulation

.PHONY: install run solar-simulation

# Install dependencies
install:
	python -m venv venv
	venv/bin/pip install -r requirements.txt

# Run the simulation
run: solar-simulation

solar-simulation: main.py
	venv/bin/python main.py

