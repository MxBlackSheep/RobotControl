"""Legacy .env source for the one-time authentication upgrade."""
import os
from pathlib import Path

from dotenv.main import DotEnv, _load_dotenv_disabled

ENV_FILE = Path(__file__).with_name(".env")


def _file_values():
    # Match the old loader's process-over-file precedence during interpolation.
    if _load_dotenv_disabled():
        return {}
    values = DotEnv(ENV_FILE, override=False).dict()
    if os.name != "nt":
        return values
    folded = {}
    for key, value in values.items():
        if value is not None:
            folded.setdefault(key.upper(), value)
    return folded


def legacy_values(*names):
    values = _file_values()
    return tuple(os.environ.get(name, values.get(name)) for name in names)
