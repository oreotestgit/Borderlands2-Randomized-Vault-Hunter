"""
Randomized Vault Hunter for Borderlands 2: the best skills of all six hunters on one character, and a random hunter's
action skill each time you use yours.

  state.py     which characters have it on, their builds, points and saves
  tree.py      the six hunters' skill trees on one character, and the skill screen's pages
  actions.py   a random action skill per use, whatever class is being played
  visuals.py   Gunzerking's second gun and the Buzz Axe Rampage on every hunter
  links.py     skills tied to one action skill, made to work with all of them
  coms.py      class mods with random skills from the six trees, their rarity and names
  settings.py  the options
  engine.py    shared plumbing
"""

from typing import Any

from mods_base import build_mod, hook, keybind
from unrealsdk.hooks import Type

from . import engine, settings, state



@keybind("Randomized Vault Hunter on / off", description="The same as the switch in the options.")
def toggle_key() -> None:
    state.want(not state.is_on())


@hook("WillowGame.WillowGameViewportClient:PostRender", Type.POST)
def _post_render(_obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    engine.frame()
    if not engine.playing():
        return
    state.tick(None)
    if state.is_on() and engine.interactive():
        state.shutdown()
        engine.say("Oreo Interactive has this built in, so this one is off")
    if state._want[0] is None and settings.on.value != state.is_on():   # another character, or it couldn't be turned on
        settings.sync(state.is_on())


def _on_enable() -> None:
    state.poke()   # turned on again while playing: this character may have it on


mod = build_mod(
    options=settings.ALL,
    keybinds=[toggle_key],
    hooks=[_post_render, *state.HOOKS],
    on_enable=_on_enable,
    on_disable=state.shutdown,
)
settings.ready[0] = True
