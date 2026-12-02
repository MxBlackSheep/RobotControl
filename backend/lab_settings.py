"""File-backed settings for this installation, with a one-time lab .env import."""
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from dotenv import dotenv_values

from backend.utils.data_paths import get_backups_path, get_path_manager
from backend.utils.filesystem import replace_file

LEGACY_ENV_FILE = Path(__file__).with_name(".env")
DEFAULT_PYHSL_INSTALL = r"C:\PyHSL"
LAB_SETTINGS = {
    "backup_folder": ("Backup folder", None, "LOCAL_BACKUP_PATH"),
    "hamilton_log_folder": ("Hamilton log folder", r"C:\Program Files\HAMILTON\LogFiles", "ROBOTCONTROL_HAMILTON_LOG_PATH"),
    "labware_database": ("Labware database", "Labwares", "ROBOTCONTROL_LABWARE_DATABASE"),
    "scheduler_start_delay": ("Scheduler start delay", "60 s", "ROBOTCONTROL_SCHEDULER_AUTOSTART_DELAY_SECONDS"),
    "automatic_recording": ("Automatic recording", "On", "ROBOTCONTROL_AUTO_RECORDING_ENABLED"),
}
DELAY_OFF = {"disable", "disabled", "none", "off", "never"}
OFF = DELAY_OFF | {"0", "false", "no"}
ON = {"1", "true", "yes", "on"}
_lock = Lock()


class SettingsUnavailable(RuntimeError):
    pass


def _default(key):
    if key == "backup_folder":
        return str(get_backups_path())
    if key == "pyhsl_install":
        return DEFAULT_PYHSL_INSTALL
    return LAB_SETTINGS[key][1]


def _validated(key, value):
    value = value.strip()
    if not value or not value.isprintable() or len(value) > 4096:
        raise ValueError("Enter a non-empty value")
    if key == "pyhsl_install" and not Path(value).is_absolute():
        raise ValueError("Enter an absolute install folder")
    if key == "labware_database" and any(char in value for char in ";{}"):
        raise ValueError("Enter a database name without semicolons or braces")
    if key == "scheduler_start_delay":
        if value.lower() in DELAY_OFF:
            return "Off"
        match = re.fullmatch(r"([0-9]{1,9})(?:\s*s)?", value, re.IGNORECASE)
        if not match:
            raise ValueError("Enter a delay in seconds or Off")
        return f"{int(match[1])} s"
    if key == "automatic_recording":
        if value.lower() in ON:
            return "On"
        if value.lower() in OFF:
            return "Off"
        raise ValueError("Enter On or Off")
    return value


def _legacy_settings():
    values = {}
    for name, value in dotenv_values(LEGACY_ENV_FILE, interpolate=False).items():
        if value is not None:
            values.setdefault(name.upper() if os.name == "nt" else name, value)
    imported = {}
    for key, (_, _, name) in LAB_SETTINGS.items():
        if name not in values:
            continue
        value = values[name].strip()
        if key == "automatic_recording":
            value = "On" if value.lower() in ON else "Off"
        elif key == "scheduler_start_delay":
            try:
                value = str(max(0, int(value)))
            except ValueError:
                pass
        try:
            imported[key] = _validated(key, value)
        except ValueError:
            continue
    return imported


def _write(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
        replace_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _settings(change=None):
    path = get_path_manager().config_path / "lab-settings.json"
    with _lock:
        try:
            migrating = False
            try:
                values = json.loads(path.read_text(encoding="utf-8-sig"))
            except FileNotFoundError:
                migrating = True
                values = _legacy_settings()
            if not isinstance(values, dict):
                raise ValueError("Expected a settings object")
            for key in LAB_SETTINGS.keys() | {"pyhsl_install"}:
                if key in values:
                    if not isinstance(values[key], str):
                        raise ValueError(f"Expected text for {key}")
                    values[key] = _validated(key, values[key])
            if change:
                key, value = change
                values[key] = value
            if migrating or change:
                _write(path, values)
            return values
        except (OSError, ValueError, RecursionError) as exc:
            raise SettingsUnavailable(f"Lab settings storage is unavailable ({path})") from exc


def get_setting(key):
    return _settings().get(key, _default(key))


def pyhsl_install_folder(value=None):
    if value is None:
        return Path(get_setting("pyhsl_install"))
    return Path(_settings(("pyhsl_install", _validated("pyhsl_install", value)))["pyhsl_install"])


def lab_settings(key=None, value=None):
    values = _settings((key, _validated(key, value)) if key is not None else None)
    rows = []
    for key, (label, _, _) in LAB_SETTINGS.items():
        default = _default(key)
        rows.append(dict(key=key, label=label, value=values.get(key, default), default=default))
    return rows
