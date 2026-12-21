# Agent guide

## Goal

Keep AI Playground easy to extend with new browser-based simulations. All
simulations should use one shared server and a server-heavy, thin-client
architecture: the server owns simulation state and computation; the browser
renders state and sends user actions.

## Current structure

- `solar_system/backend.py` contains the current Flask app and simulation logic.
- `solar_system/frontend/` contains the current browser interface.
- `tests/` contains backend tests and browser end-to-end tests.
- `Makefile` defines installation, execution, and test commands.
- Root-level simulation scripts, `server.py`, and `solar-system/` contain older
  implementations or assets. Check their usage before changing or removing them.

The current layout and Makefile do not yet fully meet the architecture and
command requirements below. Improve them when working on the relevant task;
do not assume the target structure is already implemented.

## Target structure

Organize code around a shared server and self-contained simulations. A suitable
direction is:

```text
server/                     Shared application, routing, and lifecycle
simulations/
  solar_system/
    backend/                State, simulation logic, and simulation-specific API
    frontend/               Browser rendering, controls, and assets
tests/
  shared/                   Shared-server tests
  solar_system/             Solar-system unit and integration tests
  end_to_end/               Browser tests, grouped by simulation
```

Existing paths may be retained temporarily. Move code incrementally and update
imports, tests, and documentation together. Avoid parallel implementations that
drift apart. Do not remove working behavior merely to match this tree.

## Architecture

- Use one shared server to host and route all simulations. Adding a simulation
  should require a clearly identifiable registration step, not a separate
  server or changes scattered across unrelated simulations.
- Keep simulation state, time progression, heavy calculations, and authoritative
  validation on the server. The browser handles rendering, presentation, and
  user input; it must not be the source of truth for simulation state.
- Give each simulation its own backend, frontend, assets, and tests. Put code
  shared by multiple simulations in clearly named shared modules.
- Use simulation-specific URL namespaces to avoid route and asset collisions.
  Preserve existing URLs and response formats unless a task explicitly changes
  them; update clients and tests together when contracts change.
- Define clear lifecycle boundaries for starting and stopping simulations.
  Avoid duplicate background loops, uncontrolled workers, and shared mutable
  state without appropriate synchronization.
- Keep networking, simulation logic, and rendering separate enough to test
  independently. Validate inputs and return useful errors rather than silently
  accepting invalid state.

## Makefile contract

The Makefile should provide portable, documented commands:

- `make install`: install the dependencies needed by the project.
- `make test`: run all unit and integration tests across simulations and shared
  code, **excluding end-to-end tests**.
- `make test solar-system`: run only the solar-system unit and integration tests.
  Other simulations should support the same naming pattern.
- `make test end-to-end`: run the end-to-end suite across simulations.
- `make test end-to-end solar-system`: run solar-system end-to-end tests.
- `make run`: start the shared server.
- `make run solar-system`: start the shared server with the solar-system
  simulation available. Support equivalent commands for other simulations.

These are required target behaviors, not a claim that the current Makefile
already supports them. Handle Make's multiple goals deliberately: selector goals
must not accidentally start a simulation, run extra tests, or execute twice.
Unknown selectors should fail clearly. Do not install dependencies during tests.

## Naming and code style

- Use descriptive, consistent names for files, modules, variables, and functions.
  Prefer domain terms over abbreviations or generic names such as `data` and
  `manager` when a more specific name is available.
- Use `snake_case` for Python modules, functions, and variables; `PascalCase`
  for classes; and uppercase names for constants. Use `camelCase` for
  JavaScript variables and functions.
- Keep functions focused and control flow straightforward. Reuse existing
  helpers where appropriate; avoid unnecessary abstractions and duplication.
- Group imports clearly, use type annotations where useful, and follow the
  surrounding style. Avoid unrelated reformatting.
- Comment non-obvious decisions and constraints, not obvious operations.
  Update documentation when changing behavior or commands.

## Browser UI

- Keep interfaces crisp, consistent, and responsive, with clear labels, readable
  typography, restrained visual clutter, and predictable controls.
- Support keyboard use, visible focus, sufficient contrast, and appropriate
  accessible names. Show loading, connection, and error states clearly.
- Keep simulation-specific visuals independent while sharing reusable interface
  patterns where they genuinely help.

## Testing and resource limits

- Tests can be demanding. Start with the smallest relevant test or simulation
  suite; run broader checks when feasible and when shared code changes.
- Design tests to use modest, representative inputs and deterministic fixtures.
  Avoid unnecessary high-resolution assets, long simulations, downloads, and
  concurrent workers. Clean up processes, browsers, and temporary files.
- Allow test parallelism and other resource usage to be reduced for smaller
  machines. Document any heavyweight tests and their prerequisites.
- Do not silently skip tests or report a partial run as a full pass. If a
  machine cannot run a check, report what was not run and why.
- Add focused tests for behavior, boundary cases, and failures. Test shared
  routing, simulation state, and frontend/server contracts at their boundaries.
- Keep unit and integration tests isolated from real network services. Use
  controlled clocks or random seeds where needed.
- Keep browser end-to-end tests separate. Verify that a simulation loads,
  receives server state, and responds to controls.
- The root `pygame.py` is a test stub and can shadow installed Pygame. Stub
  tests do not establish that real graphical rendering works.
