<p align="center">
  <img src="build_scripts/icon/icon-detailed.svg" alt="RobotControl icon" width="112">
</p>

<h1 align="center">RobotControl</h1>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/MxBlackSheep/RobotControl" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.14-3776AB?logo=python&amp;logoColor=white" alt="Python 3.14">
  <img src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&amp;logoColor=white" alt="FastAPI backend">
  <img src="https://img.shields.io/badge/React-frontend-61DAFB?logo=react&amp;logoColor=black" alt="React frontend">
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4" alt="Platform: Windows 10 and 11">
</p>

RobotControl is a browser-based control panel for the Hamilton liquid-handling robot in the
Shou Group at UCL. It runs on the Windows PC next to the robot and brings scheduling, the deck
camera, labware tracking and the Hamilton database into one place, on that PC or remotely
through a Cloudflare Tunnel.

![Overview page with a running method, upcoming schedules and recent runs](docs/images/overview.png)

## What it does

- **Scheduling.** RobotControl schedules and monitors one-off and recurring runs of Hamilton
  methods through HxRun and imported PyHSL protocols through the local PyHSL service. PyHSL
  runs the protocols and records their journals. Shou_Lab owns the lab setup.
  The calendar shows schedules, and run history and archived schedules are available.
  A quiet HxRun log raises an alert. When the scheduler places a recovery hold, an operator
  must clear it before dispatch resumes.
- **Camera.** Live view in the browser (H.264), one-minute rolling recordings, and an archive
  of the footage around each experiment.
- **Labware.** Tip tracking for every tip rack, and plate assignments for the Cytomat.
- **Database.** Browse tables and stored procedures, back up and restore the Hamilton SQL Server
  database, and run installable Python database packages (reports, data retrieval, preparation
  steps). See [database_packages/README.md](database_packages/README.md).
- **Logs and maintenance.** RobotControl logs, Hamilton traces, and HxRun maintenance mode.
- **System status.** CPU (with RobotControl's own share), memory, disk, database connections and
  live-view sessions.
- **Accounts.** Local users with admin and user roles. Risky actions, such as uploads and some
  database operations, only work from a browser on the robot PC itself.

## Requirements

- 64-bit Windows 10 or 11 on the robot PC.
- Hamilton VENUS with HxRun and its SQL Server instance, for scheduling and the database pages.
- [Microsoft ODBC Driver for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server)
  (18 or 17; RobotControl picks the newest one installed).
- A USB camera, if you want live view and recordings.
- For live view: Chrome or Edge 94+, Safari 16.4+ or Firefox 130+, opened on `localhost` or an
  `https://` address.

RobotControl still starts without SQL Server, Hamilton software or a camera. The affected pages
then report what is missing, and local sign-in keeps working.

## Installing

RobotControl ships as a folder containing `RobotControl.exe`, `_internal`, `ffmpeg.exe`,
the ShouLab-RC-Packages and the licence notices. Older pre-release builds are on the
[Releases page](https://github.com/MxBlackSheep/RobotControl/releases); to get the current
code, build it yourself (see [Building the Windows package](#building-the-windows-package)).

1. Install the ODBC driver on the robot PC.
2. Copy the whole `RobotControl` folder to the robot PC. `RobotControl.exe` does not run
   without the rest of the folder.
3. Start `RobotControl.exe`. It serves the app on port 8005 and opens
   <http://localhost:8005> in your browser.
4. Sign in as `admin` on the robot PC and change the built-in password when prompted.
   Remote sign-in requires the new password.

To update, stop RobotControl and back up the installation, including the active account
database if it lives outside `data`. Keep `data` and install the new executable and its
entire `_internal` folder together. Start it with the same Windows account and launch
environment so the first start can import the old sign-in settings. Keep the selected
account database at its original path until that start succeeds.

For a source checkout, also keep `backend/.env` at that path. A standard Windows bundle
ships without this file. If one was manually installed at `_internal/backend/.env`,
copy it to the same path in the new bundle before first start. A file beside the
executable is outside the loader's search path. Keep any entries still used for lab settings.

### Where things are kept

Everything RobotControl writes goes into the `data` folder next to `RobotControl.exe`.

| Path | Contents |
| --- | --- |
| `data/logs/` | Backend logs (`robotcontrol_backend.log`), rotated automatically |
| `data/videos/rolling_clips/` | The last 120 one-minute camera clips, stored as MP4 |
| `data/videos/experiments/` | Footage archived around each finished experiment |
| `data/backups/` | SQL Server database backups |
| `data/config/` | Camera selection and other runtime settings |
| `data/robotcontrol_scheduling.db` | Schedules and run history. Deleting it resets the scheduler. |
| `data/robotcontrol_auth.db` | User accounts |

### Remote access

Other PCs and phones reach RobotControl through a Cloudflare Tunnel that serves it over
HTTPS. Setup, and what remote users can and cannot do, are described in the
[remote access guide](docs/maintenance/backend/remote-access-guide.md).

## Development

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and
[Node.js 24 LTS](https://nodejs.org/en/download). Open a new PowerShell window after
installing them, then run these from the repository root:

```powershell
uv sync --locked
uv run --locked python build_scripts/shoulab_rc_packages.py
npm --prefix frontend ci
npm --prefix frontend run build
uv run --locked python build_scripts/fetch_ffmpeg.py
```

uv installs the Python version pinned in `.python-version` (3.14) into `.venv`; you don't
need a separate Python install. The last command downloads the pinned LGPL build of
`ffmpeg.exe` into `build/vendor`, which live view and clip storage use. It is checked against
its SHA-256 and is not committed.

The staging command reads the tag in `shoulab_rc_packages.tag` from a sibling
`ShouLab-RC-Packages` checkout. If it is elsewhere, pass its path as the command's
argument. When changing tags, clear the generated `build/shoulab-rc-packages` folder
before preparing the new set.

Before the first start on a PC with VENUS and saved schedules, create
`data/config/lab-settings.json` with
`{"scheduler_start_delay": "Off", "automatic_recording": "Off"}` so no scheduled runs or
recordings start on their own. These settings are read at startup and apply to development
and packaged copies (the packaged copy uses `data/config` next to `RobotControl.exe`).

Start the backend, which also serves the built frontend:

```powershell
uv run --locked python backend/main.py --host 127.0.0.1 --port 8005
```

Then open <http://127.0.0.1:8005>. For frontend work with hot reload, run
`npm --prefix frontend run dev` in a second window and use port 3005; API calls are proxied to
8005.

### Tests

```powershell
uv run --locked python -m pytest backend/tests
npm --prefix frontend run type-check
```

Browser checks use Playwright against a faked backend and need a current frontend build. How
to run them, and which spec covers which page, is in
[frontend/e2e/README.md](frontend/e2e/README.md). Checks that reach real SQL Server, ffmpeg or
packaging live in `backend/e2e`; each file's header says what it covers and how to run it.

### Dependencies

Python dependencies are declared in `pyproject.toml` and locked in `uv.lock`; commit both. Use
`uv add`, `uv remove` or `uv lock --upgrade-package <name>`. Passlib 1.7.4 and bcrypt 4.3.0 are
pinned together on purpose: newer bcrypt breaks Passlib, and changing either needs a password
migration.

### Building the Windows package

```powershell
npm --prefix frontend run build
uv run --locked python build_scripts/embed_resources.py
uv run --locked python build_scripts/shoulab_rc_packages.py
uv run --locked --group build python build_scripts/pyinstaller_build.py --output-dir dist/<name>
```

The package ends up in `dist/<name>/RobotControl`, with the app icon and `ffmpeg.exe`
included. Add `--console` to see diagnostic output in a console window. Before handing a build
over, run the packaged smoke test and walkthrough described in
[frontend/e2e/README.md](frontend/e2e/README.md).

## Repository layout

| Folder | Contents |
| --- | --- |
| `backend/` | FastAPI app (API routes, services), pytest tests and `e2e` checks |
| `frontend/` | React, TypeScript and MUI client, with Playwright checks in `e2e` |
| `database_packages/` | Database package contract, examples and authoring guide |
| `build_scripts/` | Resource embedding, PyInstaller build, ffmpeg fetch, app icon |
| `docs/` | Maintenance guides per module, change history and dated reviews ([map](docs/README.md)) |

## Contributing

Changes go through pull requests into `main`; branch naming, commit messages and release
tags are in [CONTRIBUTING.md](CONTRIBUTING.md).

## License

RobotControl is released under the [MIT License](LICENSE).

The Windows package also bundles third-party software under its own licences. `ffmpeg.exe`
is a separate LGPL 3.0 build of FFmpeg with OpenH264; their licence texts are in the
package's `THIRD_PARTY_NOTICES` folder. The Python and JavaScript libraries keep their own
licences. Hamilton, VENUS and HxRun are products of Hamilton Company; RobotControl is not
affiliated with or endorsed by Hamilton.

## Contact

Maintained by Andy Sun (sunfangziyue@gmail.com, zcbtunx@ucl.ac.uk). Please report problems
through [GitHub Issues](https://github.com/MxBlackSheep/RobotControl/issues).
