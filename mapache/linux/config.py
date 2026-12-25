"""Persistent settings in ~/.config/mapache/config.json."""
import json

from .core.paths import APP_DIR, give_to_user

CFG = APP_DIR / "config.json"


def load() -> dict:
    try:
        return json.loads(CFG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(**changes):
    data = load()
    data.update(changes)
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CFG.write_text(json.dumps(data, indent=2), encoding="utf-8")
        give_to_user(CFG)
    except OSError:
        pass
