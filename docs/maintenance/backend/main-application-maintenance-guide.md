# Main Application Maintenance Guide

This guide explains how the FastAPI entry point, logging, static assets, and build scripts fit together. For fresh setup, run `uv sync --locked` from the repository root; Python is managed by uv. The manifest and lockfile are the single dependency source. Use it whenever you touch `backend/main.py`, change startup settings, or package the app.

---

## 1. High-Level Architecture

- `backend/main.py`  
  Creates the FastAPI app, configures logging/CORS, wires routers, manages startup/shutdown, and serves static assets in both development and embedded modes.

- `backend/utils/data_paths.py`  
  `DataPathManager` decides where logs, backups, and videos live (`project_root/data/*` in dev, executable folder in compiled mode).

- `backend/utils/logging_setup.py`  
  Builds plain-text handlers for the main log and warnings-and-errors log. Imported early in `main.py`.

- API routers included by `main.py`:
  - `backend/api/auth`, `backend/api/database`, `backend/api/camera`, `backend/api/monitoring`, `backend/api/scheduling`, `backend/api/labware`, `backend/api/maintenance`, `backend/api/admin`, `backend/api/system`, `backend/api/experiments`, `backend/api/settings`.
  - `backend/api/logfiles` (restricted read-only log browser/preview API for the LogFile frontend page).

- Static asset helpers
  - `backend/services/embedded_resources.py` & generated `backend/embedded_static.py` handle single-exe mode.
  - Dev mode reads `frontend/dist` directly if the folder exists.

- Build scripts
  - `build_scripts/embed_resources.py` – bake `frontend/dist` into `backend/embedded_static.py`.
  - `build_scripts/pyinstaller_build.py` – run PyInstaller with the right hidden imports, data files, and backup preservation.
  - `build_scripts/icon/` – the app icon's SVG masters and the committed `RobotControl.ico` that packaging embeds (the build stops if it is missing). After changing the art, run `uv run --locked python build_scripts/icon/make_icon.py` (needs `frontend/node_modules` and Microsoft Edge) and commit the regenerated `.ico` and `frontend/src/favicon.svg`. Sizes 16–48 use the simplified art; `icon-16.svg` and `icon-24.svg` are copies snapped to whole pixels at those sizes, so edit them along with `icon-small.svg`.

---

## 2. Startup & Shutdown Flow

1. **Module import**  
   - Project root is added to `sys.path` before routers import, allowing relative imports inside packaged builds.

2. **Logging**  
   - `setup_logging(...)` builds handlers under `data/logs/`. All handlers share a
     filter that appends `run=<first 8 of execution_id>` while an execution context
     is active. Queueing, the job worker, restart reconciliation and run-log email
     delivery set and reset that context; unrelated lines have no tag. PyHSL start
     lines also include `pyhsl_run=<id>`.
   - `configure_uvicorn_logging()` uses the application handlers; Uvicorn access logging is disabled.

3. **Lifespan context** (`@asynccontextmanager lifespan`)  
   - Logs the version and data folder.
   - Schedules automatic start after the configured delay, 60 seconds by default.
   - Starts automatic recording if enabled.
   - Starts the HxRun maintenance enforcer service so external HxRun launches are blocked whenever the persistent flag is enabled.

4. **App creation**  
   - FastAPI app instantiates with docs at `/docs`, `/redoc`.  
   - CORS allows localhost ports used by Vite (`5173`), CRA (`3000`), and packaged app (`8005`).

5. **Signal & exit handling**  
   - Both modes pass the same app to `uvicorn.Server`. Lifespan owns cleanup, including failed startup; each stop step is attempted once. Recording stops first, so the last clip is finished before Terminate's ten-second exit can cut a slower step short.
   - In packaged builds the system-tray “Terminate” sets `server.should_exit`, waits up to ten seconds for cleanup, then forces exit.
   - Uvicorn allows open requests five seconds to finish, then cancels them so lifespan cleanup can run before the tray deadline.

6. **Shutdown block in lifespan**  
   - Cancels pending auto-start task and stops live streaming/auto-recording/scheduler/camera in a predictable order.
   - Stops the HxRun maintenance enforcer thread.

---

## 3. Static Asset Serving

1. **Embedded mode (`EMBEDDED_MODE=True`)**  
   - `serve_static` fetches bytes via `EmbeddedResourceManager.get_resource(path)`.
   - Supports ETag caching (304 responses) and sets headers like `Cache-Control`.  
   - SPA routing fallback: if a path is missing, it serves `/index.html`.

2. **Development mode** (`frontend/dist` present)  
   - `serve_static` reads files within `frontend/dist`, enforces containment and supports ETags.
   - Only routes non-API paths; asset misses return 404, while navigation routes fall back to `index.html`.

3. **When no dist exists**  
   - Backend logs “No frontend build found - API only mode.”  
   - Use this when you host the frontend separately.

4. **Embedding pipeline**  
   - Run `npm --prefix frontend run build` from the repository root.
   - Execute `uv run --locked python build_scripts/embed_resources.py` – generates `backend/embedded_static.py`.
   - Confirm logs show the number of embedded files; if zero, the script could not find `frontend/dist`.

---

## 4. Scheduler Auto-Start & Service Coordination

- Admin Settings stores folders and run settings in `data/config/lab-settings.json`. A signed-in
  administrator can read the saved settings and can change them from the computer running RobotControl.
  Restart RobotControl when the robot is idle to apply the saved settings to its services.
- Scheduler start delay accepts a number of seconds or `Off`. With `Off`, start the scheduler manually.
  Automatic recording defaults to `On`. For interface development, set both to `Off` before startup
  using `{"scheduler_start_delay":"Off","automatic_recording":"Off"}` in the dev installation's config.
- On first use the app copies the five supported settings from a legacy `backend/.env` beside the
  backend code when one exists. Once the JSON file exists, edit that file or use Admin Settings.

- Shutdown sequence order matters:  
  1. Stop camera (saves clips).  
  2. Stop auto-recording (releases watchers).  
  3. Stop live streaming and scheduler.

- Startup logs show the version, mode, address, data folder and scheduler startup. Service failures retain warnings and errors.

---

## 5. Logging & Data Directory Expectations

- **DataPathManager**  
  - Dev: base path = project root.  
  - Compiled: base path = folder containing `RobotControl.exe`.

- **Folders it ensures** (`data/` under base path): `backups`, `videos`, `logs`, `config`, `temp`.

- **Log history**
  - Main and warnings-and-errors logs rotate daily into `data/logs/history` as gzip files and are kept indefinitely.
  - Only the live `robotcontrol_backend.log` and `robotcontrol_backend_error.log` stay in `data/logs/`.
  - Backup messages use the main log. Existing `backup_service.log` files are left in place.
  - Routine requests and expired access tokens do not fill the normal log; invalid tokens and failures remain visible.

---

## 6. Packaging Pipeline (PyInstaller)

1. **Prepare frontend**  
   - `npm --prefix frontend ci` followed by `npm --prefix frontend run build` (repository root).

2. **Embed resources**  
   - `uv run --locked python build_scripts/embed_resources.py` → `backend/embedded_static.py`.

3. **Build executable**  
   - `uv run --locked --group build python build_scripts/pyinstaller_build.py --layout onedir` (or `--layout onefile`).
   - Script collects application modules and embedded assets without copying backend source, local `.env` files, runtime data, or tests into the bundle. PyInstaller runs through the same uv environment as the application.
   - pandas/openpyxl are explicit hidden imports for uploaded reports, using standard PyInstaller hooks for runtime extensions/data. Do not use `--collect-all pandas`: it also bundles the library's test suite. Backend E2E/unit packages and pandas/numpy/openpyxl test packages are excluded. Public runtime helpers such as `numpy.testing` are separate from test suites and may be imported by the libraries.
   - `backend.e2e.packaged_database_smoke` inspects both the frozen Python archive and support files for test suites, then generates Excel through pandas/openpyxl in a relocated executable.

4. **Output**  
   - `dist/RobotControl/RobotControl.exe` (onedir) or `dist/RobotControl.exe` (onefile).  
   - Restored backups end up inside `dist/.../data/backups`.

5. **System tray**  
   - Compiled mode attempts to launch a tray icon (`backend/utils/system_tray.py`). Failures are logged but non-fatal.
   - The tray image is `build_scripts/icon/RobotControl.ico` (bundled at the same path) with a status dot: starting orange, running green, stopped/error red. pystray loads the image at `SM_CXICON` and `LoadImage` smooths any stretch, so the frame for the tray's own size (`SM_CXSMICON`) is pixel-doubled to the handle size when that is a whole multiple. If the ICO cannot be read, the tray shows the plain drawn status icon and logs one warning.

---

## 7. Common Maintenance Tasks

| Task | Where | Step-by-step |
|------|-------|--------------|
| Add a new API router | `backend/main.py` | Import router, `app.include_router(new_router, prefix="/api/new", tags=["new"])`. Ensure package listed in PyInstaller hidden imports. |
| Update LogFile allowlisted folders | `backend/api/logfiles.py` (`LOGFILE_SOURCES`) | Add/edit source IDs + Windows paths. Keep IDs stable because frontend stores selected source by ID. |
| Update allowed CORS origins | `app.add_middleware(CORSMiddleware, allow_origins=[...])` | Add your host or port, redeploy backend, confirm browser requests include it. |
| Change default port | `backend/main.py:main()` | Run `uv run --locked python backend/main.py --port 9000` (dev) or package with `--port`. For service installs, wrap command in a shortcut/batch file. |
| Force scheduler to stay off | Set Scheduler start delay to `Off` | Restart the backend and confirm the logs say “Scheduler auto-start disabled by configuration.” |

---

## 8. Quick Reference

| Function / Block | Purpose | Notes |
|------------------|---------|-------|
| `_env_flag`, `_env_int`, `_env_scheduler_autostart_delay` | Parse env vars | Keeps parsing defensive; reuse when adding toggles. |
| `lifespan(app)` | Startup/shutdown manager | Place new service boot/shutdown here so behaviour mirrors packaged build. |
| `lifespan` | Service lifetime | One cleanup sequence covers normal stop and failed startup. |
| `serve_static` | Static asset delivery | Always check path does not start with `api/` to avoid swallowing API routes. |
| `configure_uvicorn_logging()` | Puts uvicorn under our handlers | Call again after changing handlers if you reload configuration. |
| `build_scripts/embed_resources.embed_frontend_resources()` | Embed static files | Run after every frontend build; ensures PyInstaller finds `backend/embedded_static.py`. |
| `build_scripts/pyinstaller_build.build_with_pyinstaller(...)` | Compile executable | Accepts `layout` (`onefile` / `onedir`) and `console` flag. |

---

## 9. When Something Goes Wrong

1. **App boots but routers 404**  
   - Verify `app.include_router` entries exist and prefixes match expected paths.  
   - Check PyInstaller hidden imports; missing routers during packaging cause `/api/...` to 404 in the executable.

2. **Static files return 404 in packaged build**  
   - Ensure `backend/embedded_static.py` exists and `EMBEDDED_MODE` is `True` (happens automatically when running as PyInstaller bundle).  
   - From the repository root, run `uv run --locked python -c "from backend.services.embedded_resources import get_resource_manager; print(get_resource_manager().get_resource('index.html') is not None)"` before rebuilding. Then start the executable and check `/` and a JavaScript asset URL to verify the compiled bundle itself.

3. **Scheduler auto-starts when it should not**  
   - Confirm env var is exactly `disable`/`off`/`never`. A blank string resets to default (60 seconds).  
   - Check logs for “Scheduler auto-start scheduled to run…” to confirm value being used.

4. **Logs missing or stuck under wrong path**  
   - On Windows, lack of permissions can block directory creation. Check `data/logs` exists; if not, run backend as Administrator once to create it.  
   - If `data` ends up next to the executable unexpectedly, inspect `DataPathManager._initialize_paths` – maybe `sys._MEIPASS` changed.

5. **PyInstaller build fails with missing module**  
   - Add `--hidden-import` or `--collect-submodules` entry in `pyinstaller_build.py`.  
   - Run build again; watch console output to confirm PyInstaller sees the added module.

6. **Graceful shutdown hangs**  
   - Look for service logs that never return (e.g., camera stop). Add timeouts or `try/except` near offending service’s stop call.  
   - If running via Windows service, ensure signals propagate; use `Ctrl+C` during testing to validate.

Follow these patterns and the backend entry point will stay predictable across local development, packaging, and deployment.
