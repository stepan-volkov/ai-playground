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
│       │   ├── asteroids.py  # Deterministic main-asteroid-belt model
│       │   ├── textures.py   # Procedural PBR texture generation
│       │   └── models.py     # Planet/moon/belt data models
│       └── frontend/          # Browser rendering, controls, and assets
│           ├── index.html
│           └── src/
│               └── index.js
│
├── tests/                     # Tests
│   ├── solar_system/         # Solar system unit and integration tests
│   │   ├── test_simulation.py
│   │   ├── test_asteroids.py
│   │   ├── test_textures.py
│   │   └── test_api.py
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

### Lightweight test profile

The unit and HTTP integration suites run fast on a laptop or another Mac.
When `SOLAR_LIGHT_TEST=1` is set the simulation, belt, and texture pipeline run
in a fast, low-memory profile: Sun + Earth + 1 moon + 25 asteroids, with
`64x32` procedural textures written to a temporary directory (override the
directory with `SOLAR_LIGHT_CACHE_DIR`). `make test` always drives tests in
this profile, so the suite finishes in seconds.

Environment variables honored:

- `SOLAR_LIGHT_TEST=1` — enable the light test profile (enabled automatically for `make test`).
- `SOLAR_LIGHT_CACHE_DIR=<dir>` — cache directory override for the light profile.

### Run Server

```bash
# Start the shared server (binds to 0.0.0.0, reachable on the LAN)
make run

# Start with solar system simulation
make run solar-system
```

The default bind host is `0.0.0.0`, so the simulation is reachable from other
devices on the same network at `http://<this-machine-LAN-IP>:5000/solar-system/`
(the startup log prints the LAN URL). Pass `--host 127.0.0.1` (e.g.
`python3 -m server.app --host 127.0.0.1`) to bind to localhost only.

Note: macOS/Linux firewalls may ask to allow incoming connections on the
chosen port the first time the server runs with `0.0.0.0`.

## Simulation controls

The solar-system viewer supports:

- **Left-click + drag** — orbit and tilt the camera around the current focus
  target with inertial damping (full 3D inspection from top-down ecliptic views
  to low grazing angles).
- **Scroll** — zoom smoothly toward the 3D point/planet under the cursor
  (raycast against bodies and the ecliptic plane) rather than toward the origin.
- **Click a planet, moon, or the Sun** — lock the camera and follow that body
  as it orbits.
- **Reset View button / `R` key** — smoothly fly the camera back to the default
  angled overview.
- **Camera min distance** scales with the focused body's radius so you can zoom
  right up to a planet's cloud tops, rings, or craters without clipping. When
  the cursor hits an asteroid during a zoom, min distance and near plane scale
  with that rock's radius instead, so the belt can be inspected up close.

Generated textures (albedo, normal, roughness) are produced by the server on
startup and cached to `simulations/solar_system/backend/texture_cache/`.
`make generate-textures` regenerates them explicitly.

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
