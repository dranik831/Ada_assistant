"""Local sprite layout shared by the launcher and the pet process."""
import json

from settings_store import CONFIG_DIR, _write

PATH = CONFIG_DIR / 'pet.json'
SPRITE_HEIGHTS = {'idle': 170, 'work': 330, 'watch': 168, 'blink': 330, 'float': 330, 'click': 330}
DEFAULTS = {'anchor_x': 171, 'anchor_y': 185, 'panel_offset_y': 0, **SPRITE_HEIGHTS}
LIMITS = {'anchor_x': (0, 341), 'anchor_y': (0, 359),
          'panel_offset_y': (-169, 190),
          **dict.fromkeys(SPRITE_HEIGHTS, (16, 330))}


def load():
    try:
        values = json.loads(PATH.read_text('utf-8'))
    except (OSError, ValueError):
        return DEFAULTS.copy()
    if not isinstance(values, dict):
        return DEFAULTS.copy()
    result = DEFAULTS.copy()
    for key, (low, high) in LIMITS.items():
        value = values.get(key)
        if type(value) is int and low <= value <= high:
            result[key] = value
    return result


def save(values):
    for key, (low, high) in LIMITS.items():
        if type(values[key]) is not int or not low <= values[key] <= high:
            raise ValueError(f'{key}: {low}–{high} px')
    _write(PATH, json.dumps(values, indent=2) + '\n')
