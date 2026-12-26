# AI Playground - Browser-Based Simulations

A server-heavy, thin-client architecture for browser-based simulations.

## Project Structure

```
.
├── server/                    # Shared application, routing, and lifecycle
│   ├── __init__.py
│   ├── app.py                # Shared Flask app with simulation routing
│   └── routes/
│       ├── __init__.py
│       ├── solar_system.py   # Solar system simulation routes
│       ├── ragdoll.py        # Ragdoll launch & fall routes
│       └── biodefense.py     # Biodefense simulation routes
│
├── simulations/               # Self-contained simulations
│   ├── solar_system/
│   │   ├── backend/           # State, simulation logic, and simulation-specific API
│   │   │   ├── __init__.py
│   │   │   ├── simulation.py # Orbital simulation logic
│   │   │   ├── asteroids.py  # Deterministic main-asteroid-belt model
│   │   │   ├── textures.py   # Procedural PBR texture generation
│   │   │   └── models.py     # Planet/moon/belt data models
│   │   └── frontend/          # Browser rendering, controls, and assets
│   │       ├── index.html
│   │       └── src/
│   │           └── index.js
│   ├── ragdoll/              # Ragdoll launch & fall (V2)
│       ├── backend/
│       │   ├── __init__.py
│       │   ├── models.py     # Anatomical nodes, radii, masses, bones, constants
│       │   ├── arenas.py     # Arena presets (staircase, wall gauntlet, pendulum)
│       │   ├── physics.py    # Verlet + PBD physics engine (pure stdlib)
│       │   └── simulation.py # Authoritative state, lifecycle, and loop
│       └── frontend/
│           ├── index.html    # 2D canvas viewer + controls HUD
│           └── src/
│               └── index.js
│   └── biodefense/          # Zombie tower defense
│       ├── backend/
│       │   ├── config.py     # Strict zombie/building/core tiers
│       │   ├── maps.py       # Map presets (obstacles, deposits, waves)
│       │   ├── models.py     # Pydantic request/response/snapshot schemas
│       │   ├── pathfinding.py# Cached A* + crowd separation
│       │   ├── saves.py      # File-backed save slots (gitignored data)
│       │   └── simulation.py # 60 Hz engine: fog, waves, combat
│       └── frontend/
│           └── index.html    # Dark tactical viewer + controls
│
├── tests/                     # Tests
│   ├── solar_system/         # Solar system unit and integration tests
│   │   ├── test_simulation.py
│   │   ├── test_asteroids.py
│   │   ├── test_textures.py
│   │   └── test_api.py
│   ├── ragdoll/              # Ragdoll physics, obstacle, damage, and API tests
│   │   ├── test_physics.py
│   │   ├── test_obstacles.py
│   │   ├── test_damage.py
│   │   └── test_api.py
│   ├── biodefense/          # Biodefense unit and integration tests
│   └── end_to_end/           # Browser tests, grouped by simulation
│       └── solar_system/
│           ├── conftest.py
│           └── test_solar_system_browser.py
│
├── Makefile                   # Build and test commands
├── requirements.txt           # Python dependencies
└── AGENTS.md                  # Project guidelines
```

Generated artifacts are not committed: `texture_cache/`, `backend/assets/`,
`server/assets/`, and `simulations/biodefense/backend/save_data/` are
created on demand and ignored by git.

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
make test solar-system        # or make test-solar-system

# Run ragdoll tests only
make test ragdoll             # or make test-ragdoll

# Run biodefense tests only
make test biodefense         # or make test-biodefense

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

# Start with only the solar-system simulation
make run solar-system

# Start with only the ragdoll simulation
make run ragdoll

# Start with only the biodefense simulation
make run biodefense
```

The default bind host is `0.0.0.0`, so the simulations are reachable from
other devices on the same network (e.g.
`http://<this-machine-LAN-IP>:5000/solar-system/`,
`http://<this-machine-LAN-IP>:5000/ragdoll/`, and
`http://<this-machine-LAN-IP>:5000/biodefense/`; the startup log prints the
LAN URLs). Pass `--host 127.0.0.1` (e.g.
`python3 -m server.app --host 127.0.0.1`) to bind to localhost only.
`--simulation solar-system` / `--simulation ragdoll` /
`--simulation biodefense` / `--simulation all` controls which
simulations are exposed (default: `all`).
The default port is `5000`; override it for any `make run` target with the
`PORT` environment variable, e.g. `make run ragdoll PORT=5003`.

Note: macOS/Linux firewalls may ask to allow incoming connections on the
chosen port the first time the server runs with `0.0.0.0`.

## Simulation controls

### Ragdoll Launch & Fall (`/ragdoll`)

- **Arena** select — Staircase & Ramp, Breakable Wall Gauntlet, or Spinning
  Pendulum Course (switching resets the simulation and damage counters).
- **Launch Angle / Power / Spin** sliders — choose the launch impulse
  (10°–80°, 5–40 m/s, -8–+8 rad/s).
- **Launch** — fling the ragdoll from the launcher into the arena.
- **Play / Pause / Reset** — control simulation lifecycle. Keyboard: `Space`
  pause/resume, `L` launch, `R` reset.
- **Slow-Mo 0.25x / 1.0x** — speed multiplier for inspection.
- **Helmet** toggle — show/hide the helmet and visor on the head.
- Live telemetry: height, speed, peak impact g-force, distance traveled, and
  sim state.
- **Post-Launch Damage Report** — once the ragdoll settles, a dismissible
  report card shows total damage score, peak G-force, distance traveled,
  obstacles smashed, and a per-limb breakdown (Head, Neck, Torso, Left/Right
  Arm, Left/Right Leg) with severity badges (Uninjured, Bruised, Sprained /
  Strained, Fractured). Toggle it any time with the Report button or press it
  closed; the **Relaunch** button restarts the flight.

The ragdoll is a 19-node, anatomically proportioned figure with capsule limb
collisions and joint angle limits; its physics runs in a 120 Hz sub-stepped
Verlet/PBD engine on the server:

- **Static & kinematic hazards** — angled ramps, staircase steps, elevated
  platforms, and a motorized rotating spinner/pendulum beam that transfers
  tangential velocity and angular impulse to struck limbs.
- **Dynamic props** — stackable crates and barrels that topple and scatter on
  impact.
- **Breakable walls** — multi-segment panels with an impact-force threshold;
  above it, a panel fractures into debris shards while slightly decelerating
  the ragdoll.

Per-node damage (cumulative impulse, peak G-force, hits, stress) is tracked
server-side and aggregated into the `damage_report` object exposed in
`/ragdoll/state` alongside the physics state. The browser only renders
`/ragdoll/state` and posts control actions back — all simulation state,
time progression, heavy calculation, and validation stay on the server.

### Solar System (`/solar-system`)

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
