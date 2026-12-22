"""The options, and keeping the on/off switch in step with the character being played."""

from __future__ import annotations

from typing import Any

from mods_base import BoolOption, SliderOption

ready = [False]      # the saved settings are read
_syncing = [False]   # we are moving the switch ourselves


def _on(_opt: Any, value: Any) -> None:
    if ready[0] and not _syncing[0]:
        from . import state

        state.want(bool(value))


def _points(_opt: Any, _value: Any) -> None:
    if ready[0]:
        from . import state

        state.poke()


on = BoolOption(
    "on", False, display_name="Randomized Vault Hunter on", on_change_anytime=_on,
    description="Every hunter's skill trees on your character, class mods with random skills, and a random hunter's action skill each "
                "use. Stays with this character until you turn it off; your own build is kept safe and comes back.",
)
points = SliderOption(
    "points", 2, min_value=1, max_value=10, step=1, is_integer=True, display_name="Skill points per level", on_change_anytime=_points,
    description="2 fills about 40% of the trees by level 80; 5 maxes everything near level 80.",
)
new = BoolOption(
    "new_characters", False, display_name="New characters start randomized",
    description="On: every new character you make is a Randomized Vault Hunter from level 1.",
)
ALL = [on, points, new]
_KEYS = {"rando.vh_points": points, "rando.vh_new": new}


def get(key: str, _default: Any) -> Any:
    return _KEYS[key].value


def sync(value: bool) -> None:
    _syncing[0] = True
    try:
        if on.value != value:
            on.value = value
    finally:
        _syncing[0] = False
