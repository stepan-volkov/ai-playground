# Project Restructuring Plan

## Current Structure Issues

1. **Root-level simulation scripts** - `bacteria_simulation.py`, `solar_system.py`, `server.py`, `pygame.py` should be removed or moved
2. **Tests in wrong location** - Tests should be in `tests/shared/` and `tests/solar_system/`
3. **Missing `server/` directory** - Shared application routing should be in `server/`
4. **Makefile doesn't match requirements** - Needs to support the full contract from AGENTS.md
5. **Test file paths hardcoded** - Tests use `/home/bkb/ai-playground/solar_system` instead of relative paths
6. **No `requirements.txt`** - Dependencies not clearly defined

## Target Structure

```
server/
  __init__.py
  app.py              # Shared Flask app with simulation routing
  routes/
    __init__.py
    solar_system.py   # Solar system simulation routes

simulations/
  solar_system/
    backend/
      __init__.py
      simulation.py   # Orbital simulation logic
      textures.py     # Texture generation functions
      models.py       # Planet/moon data models
    frontend/
      index.html
      src/
        index.js
        hud.js
    assets/
      three.min.js
      viewer.js
    texture_cache/     # Cached textures

tests/
  shared/
    __init__.py
    conftest.py
    test_server.py    # Shared server tests
  solar_system/
    __init__.py
    test_simulation.py
    test_textures.py
  end_to_end/
    test_e2e.py

Makefile
requirements.txt
AGENTS.md
README.md
```

## Migration Steps

1. Create directory structure
2. Move `solar_system/backend.py` → `server/routes/solar_system.py`
3. Split backend.py into simulation.py and textures.py
4. Move tests to appropriate locations
5. Update Makefile
6. Create requirements.txt
7. Update all imports
8. Test everything works
