__version__ = "0.1.0"
__major_version__ = "0"
__config_file_version__ = "3"

import os
from pathlib import Path


def _config_dir() -> Path:
    """User config dir. Portable: honor VIPDF_CONFIG_DIR, else follow OS
    conventions (never a hard-coded path)."""
    override = os.environ.get("VIPDF_CONFIG_DIR")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "vipdftranslate"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "vipdftranslate"


# Constants for configuration paths
DEFAULT_CONFIG_DIR = _config_dir()
DEFAULT_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_CONFIG_FILE = DEFAULT_CONFIG_DIR / f"config.v{__config_file_version__}.toml"
WRITE_TEMP_CONFIG_FILE = (
    DEFAULT_CONFIG_DIR / f"config.v{__config_file_version__}.temp.toml"
)
VERSION_DEFAULT_CONFIG_DIR = DEFAULT_CONFIG_DIR / "default"
VERSION_DEFAULT_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
VERSION_DEFAULT_CONFIG_FILE = VERSION_DEFAULT_CONFIG_DIR / f"{__version__}.toml"