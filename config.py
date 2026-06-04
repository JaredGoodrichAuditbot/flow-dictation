"""
Tiny persistent settings store for Flow.

Saved to a user-writable folder (%LOCALAPPDATA%\\Flow\\config.json) so it works
even when the app is installed to Program Files.
"""

import json
import os

APP_NAME = "Flow"
DEFAULTS = {
    "model": "parakeet",
    "cleanup": False,
    "hotkey": "right ctrl",
    "learn_from_edits": False,
    "wake_word": True,
}


def _config_dir():
    base = (os.environ.get("LOCALAPPDATA")
            or os.environ.get("APPDATA")
            or os.path.expanduser("~"))
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def config_path():
    return os.path.join(_config_dir(), "config.json")


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update(data)
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        return True
    except OSError:
        return False
