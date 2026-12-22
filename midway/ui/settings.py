"""Local settings persistence and global hotkey specification parsing."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOTKEY = "Ctrl+Alt+H"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

_MODIFIER_ALIASES: dict[str, tuple[int, str]] = {
    "ctrl": (MOD_CONTROL, "Ctrl"),
    "control": (MOD_CONTROL, "Ctrl"),
    "alt": (MOD_ALT, "Alt"),
    "shift": (MOD_SHIFT, "Shift"),
    "win": (MOD_WIN, "Win"),
    "meta": (MOD_WIN, "Win"),
}

_CANONICAL_MODIFIER_ORDER: tuple[tuple[int, str], ...] = (
    (MOD_CONTROL, "Ctrl"),
    (MOD_ALT, "Alt"),
    (MOD_SHIFT, "Shift"),
    (MOD_WIN, "Win"),
)

_MAIN_KEYS: dict[str, tuple[int, str]] = {}

for _code in range(ord("A"), ord("Z") + 1):
    _ch = chr(_code)
    _MAIN_KEYS[_ch.lower()] = (_code, _ch)

for _code in range(ord("0"), ord("9") + 1):
    _ch = chr(_code)
    _MAIN_KEYS[_ch] = (_code, _ch)

for _idx in range(1, 13):
    _MAIN_KEYS[f"f{_idx}"] = (0x6F + _idx, f"F{_idx}")

_SPECIAL_KEYS: dict[str, tuple[int, str]] = {
    "space": (0x20, "Space"),
    "tab": (0x09, "Tab"),
    "insert": (0x2D, "Insert"),
    "ins": (0x2D, "Insert"),
    "delete": (0x2E, "Delete"),
    "del": (0x2E, "Delete"),
    "home": (0x24, "Home"),
    "end": (0x23, "End"),
    "pageup": (0x21, "PageUp"),
    "pgup": (0x21, "PageUp"),
    "pagedown": (0x22, "PageDown"),
    "pgdown": (0x22, "PageDown"),
    "up": (0x26, "Up"),
    "down": (0x28, "Down"),
    "left": (0x25, "Left"),
    "right": (0x27, "Right"),
}
_MAIN_KEYS.update(_SPECIAL_KEYS)


def default_settings_path() -> Path:
    """Return the default path for Midway Advisor local settings."""
    override = os.environ.get("MIDWAY_CONFIG_PATH", "").strip()
    if override:
        return Path(override)
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "MidwayAdvisor" / "settings.json"
        return Path.home() / "AppData" / "Roaming" / "MidwayAdvisor" / "settings.json"
    return Path.home() / ".config" / "MidwayAdvisor" / "settings.json"


def parse_hotkey(spec: str) -> tuple[int, int, str]:
    """Parse and canonicalize a global hotkey string.

    Returns ``(modifiers_mask, vk_code, canonical_str)`` without ``MOD_NOREPEAT``.
    Raises ``ValueError`` with a concise Chinese message on invalid input.
    """
    if not isinstance(spec, str):
        raise ValueError("快捷键格式无效，请使用如 Ctrl+Alt+H 的组合键")

    text = spec.strip()
    if not text:
        raise ValueError("快捷键不能为空，请设置如 Ctrl+Alt+H 的组合键")

    raw_tokens = text.split("+")
    modifiers = 0
    main_key: tuple[int, str] | None = None

    for raw in raw_tokens:
        token = raw.strip()
        if not token:
            raise ValueError("快捷键格式无效，包含空白按键项")
        key = token.lower()
        if key in _MODIFIER_ALIASES:
            mod_bit, _ = _MODIFIER_ALIASES[key]
            modifiers |= mod_bit
        elif key in _MAIN_KEYS:
            if main_key is not None:
                raise ValueError("快捷键只能包含一个主键")
            main_key = _MAIN_KEYS[key]
        else:
            raise ValueError(f"不支持的按键：{token}")

    if main_key is None:
        raise ValueError("快捷键缺少主键，请使用如 Ctrl+Alt+H 的组合键")
    if modifiers == 0:
        raise ValueError("全局快捷键至少需要一个修饰键（Ctrl / Alt / Shift / Win）")

    vk_code, canonical_key = main_key
    parts = [name for bit, name in _CANONICAL_MODIFIER_ORDER if modifiers & bit]
    parts.append(canonical_key)
    return modifiers, vk_code, "+".join(parts)


@dataclass
class Settings:
    toggle_hotkey: str = DEFAULT_HOTKEY
    auto_attach_dota2: bool = True


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from JSON, falling back cleanly to defaults on any error."""
    target = Path(path) if path is not None else default_settings_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return Settings()

    if not isinstance(data, dict):
        return Settings()

    auto_attach = data.get("auto_attach_dota2", True)
    if not isinstance(auto_attach, bool):
        auto_attach = True

    raw_hotkey = data.get("toggle_hotkey")
    if not isinstance(raw_hotkey, str):
        return Settings(auto_attach_dota2=auto_attach)

    try:
        _, _, canonical = parse_hotkey(raw_hotkey)
    except ValueError:
        return Settings(auto_attach_dota2=auto_attach)

    return Settings(toggle_hotkey=canonical, auto_attach_dota2=auto_attach)


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Validate, normalize, and atomically save settings as UTF-8 JSON."""
    _, _, canonical = parse_hotkey(settings.toggle_hotkey)
    target = Path(path) if path is not None else default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    payload_obj: dict[str, object] = {"toggle_hotkey": canonical}
    if settings.auto_attach_dota2 is False:
        payload_obj["auto_attach_dota2"] = False
    payload = json.dumps(payload_obj, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target
