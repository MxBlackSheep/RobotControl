"""Compatibility with backend/.env for the six lab settings awaiting admin Settings."""
import os
from functools import lru_cache
from pathlib import Path

from dotenv.main import DotEnv

ENV_FILE = Path(__file__).with_name(".env")
LAB_SETTINGS = (
    "LOCAL_BACKUP_PATH",
    "ROBOTCONTROL_AUTO_RECORDING_ENABLED",
    "ROBOTCONTROL_SCHEDULER_AUTOSTART_DELAY_SECONDS",
    "ROBOTCONTROL_LABWARE_DATABASE",
    "ROBOTCONTROL_PYHSL_DATA_DIR",
    "ROBOTCONTROL_HAMILTON_LOG_PATH",
)


def _file_values():
    # Match the old loader's process-over-file precedence during interpolation.
    return DotEnv(ENV_FILE, override=False).dict()


def legacy_values(*names):
    values = _file_values()
    return tuple(os.environ.get(name, values.get(name)) for name in names)


@lru_cache(maxsize=1)
def _lab_defaults():
    values = _file_values()
    return {name: values.get(name) for name in LAB_SETTINGS}


def lab_setting(name, default=None):
    value = os.environ.get(name, _lab_defaults()[name])
    return default if value is None else value
