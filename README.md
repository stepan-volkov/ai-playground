# AI Playground - Solar System Simulation

A server-heavy, thin-client architecture for browser-based simulations.

## Project Structure

```
.
├── server/                    # Shared application, routing, and lifecycle
│   ├── __init__.py
│   ├── app.py                # Shared Flask app with simulation routing
│   └── routes/
│       ├── __init__.py
│       └── solar_system.py   # Solar system simulation routes
│
├── simulations/               # Self-contained simulations
│   └── solar_system/
│       ├── backend/           # State, simulation logic, and simulation-specific API
│       │   ├── __init__.py
│       │   ├── simulation.py # Orbital simulation logic
│       │   ├── textures.py   # Texture generation functions
│       │   └── models.py     # Planet/moon data models
│       └── frontend/          # Browser rendering, controls, and assets
│           ├── index.html
│           └── src/
│               └── index.js
│
├── tests/                     # Tests
│   ├── solar_system/         # Solar system unit and integration tests
│   │   ├── test_simulation.py
│   │   └── test_textures.py
│   └── end_to_end/           # Browser tests, grouped by simulation
│       └── solar_system/
│           ├── conftest.py
│           └── test_solar_system_browser.py
│
├── Makefile                   # Build and test commands
├── requirements.txt           # Python dependencies
└── AGENTS.md                  # Project guidelines
```

Generated artifacts are not committed: `texture_cache/`, `backend/assets/`, and
`server/assets/` are created on demand and ignored by git.

## Architecture

- **Shared Server**: One Flask application hosts and routes all simulations
- **Server-Heavy**: All heavy computation (simulation state, time progression, texture generation) runs on the server
- **Thin Client**: Browser handles rendering, presentation, and user input only
- **Self-Contained**: Each simulation has its own backend, frontend, assets, and tests

## Quick Start

### Install Dependencies

```bash
make install
```

### Run Tests

```bash
# Run all unit and integration tests
make test

# Run solar system tests only
make test solar-system

# Run end-to-end tests
make test end-to-end

# Run solar system end-to-end tests
make test end-to-end solar-system
```

The browser end-to-end tests require Playwright plus a system Chrome/Chromium
and use the system `python3` interpreter (it is not part of the `venv`).

### Run Server

```bash
# Start the shared server
make run

# Start with solar system simulation
make run solar-system
```

## Development

### Linting and Formatting

```bash
# Lint code
make lint

# Format code
make format

# Check imports
make check-imports

# Full check
make check
```

## Adding a New Simulation

1. Create a new simulation directory under `simulations/`
2. Implement the simulation logic in `backend/`
3. Create the frontend in `frontend/`
4. Add routes to `server/routes/`
5. Add tests in `tests/`
6. Register the simulation in `server/app.py`

## License

MIT
