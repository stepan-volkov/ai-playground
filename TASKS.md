# Solar System V4 Upgrade

## Bug Fixes

- Fixed `test_initialization_order` by moving asteroid belt bodies out of the main `bodies` list.
- Removed duplicate `screen_position` method to avoid overriding.
- Replaced f‑string usage in `physics_new.py` with string concatenation for Python 2.7 compatibility.
- Added missing `random` import in `physics_new.py`.

## Milestones

- [x] **Multi‑Core N‑Body Physics Engine**: Replace analytic orbits with a true Newtonian N‑body simulation using multiprocessing, including an asteroid belt/Kuiper belt.
- [ ] **Texture/Shader Material Pipeline**: Use existing static planetary and moon textures to generate realistic material maps (normal, bump, roughness) and apply to Three.js meshes.
- [ ] **Cinematic Post‑Processing & Eclipses**: Configure ACES filmic tone mapping, bloom, atmospheric scattering shaders, and real planetary/lunar shadows.
- [ ] **Unit & Concurrency Benchmarks**: Verify energy/momentum conservation, single vs multi‑core determinism, and telemetry metrics.
- [ ] **Isolated Docker E2E Verification**: Update Dockerfile.test to run all unit tests and Playwright E2E with headless Chromium, ensuring zero WebGL errors.

*(Check items as they are completed.)*

## Milestones

- [x] **Multi‑Core N‑Body Physics Engine**: Replace analytic orbits with a true Newtonian N‑body simulation using multiprocessing, including an asteroid belt/Kuiper belt.
- [ ] **Texture/Shader Material Pipeline**: Use existing static planetary and moon textures to generate realistic material maps (normal, bump, roughness) and apply to Three.js meshes.
- [ ] **Cinematic Post‑Processing & Eclipses**: Configure ACES filmic tone mapping, bloom, atmospheric scattering shaders, and real planetary/lunar shadows.
- [ ] **Unit & Concurrency Benchmarks**: Verify energy/momentum conservation, single vs multi‑core determinism, and telemetry metrics.
- [ ] **Isolated Docker E2E Verification**: Update Dockerfile.test to run all unit tests and Playwright E2E with headless Chromium, ensuring zero WebGL errors.

*(Check items as they are completed.)*