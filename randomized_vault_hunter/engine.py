"""The bits of plumbing the other files share: the player, timers, map changes, small helpers. Game thread only."""

from __future__ import annotations

import math
import sys
import time
from typing import Any, Callable

import unrealsdk
from mods_base import get_ordered_mod_list, get_pc
from ui_utils import show_hud_message
from unrealsdk import logging

NAME = "Randomized Vault Hunter"
always: dict[str, Callable[[], None]] = {}          # every frame
world_changed: dict[str, Callable[[], None]] = {}   # a new map: old pawns are gone
_later: list[tuple[float, Callable[[], None], bool]] = []
_world = [0]


def warn(text: str) -> None:
    logging.warning(f"[Randomized Vault Hunter] {text}")


def error(text: str) -> None:
    logging.error(f"[Randomized Vault Hunter] {text}")


# ---------------------------------------------------------------- the player

def local_pc() -> Any:
    return get_pc(possibly_loading=True)


pc = local_pc


def cls(name: str) -> Any:
    return unrealsdk.find_class(name)


def is_a(obj: Any, name: str) -> bool:
    return obj is not None and obj.Class._inherits(cls(name))


def _driver(pawn: Any) -> Any:
    """The own pawn, also while driving."""
    if pawn is None or is_a(pawn, "WillowPlayerPawn"):
        return pawn
    return getattr(pawn, "Driver", None)


def pawn() -> Any:
    me = local_pc()
    return _driver(me.Pawn) if me is not None else None


def same(a: Any, b: Any) -> bool:
    return a is not None and b is not None and a._get_address() == b._get_address()


def find(kind: str, path: str) -> Any:
    try:
        return unrealsdk.find_object(kind, path)
    except ValueError:
        return None


# ---------------------------------------------------------------- frames

def later(delay: float, fn: Callable[[], None], playing: bool = True) -> None:
    """fn after that many seconds, from a frame of its own. Dropped when the map changes. playing: not while paused."""
    _later.append((time.monotonic() + delay, fn, playing))


def _run(name: str, fn: Callable[[], None]) -> None:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one job failing must not stop the others
        warn(f"{name}: {exc!r}")


def frame() -> None:
    me = local_pc()
    world = me.WorldInfo if me is not None else None
    key = world._get_address() if world is not None else 0
    if key != _world[0]:
        _world[0] = key
        _later.clear()
        for name, fn in list(world_changed.items()):
            _run(name, fn)
    for name, fn in list(always.items()):
        _run(name, fn)
    if _later:
        now, paused = time.monotonic(), world is None or world.Pauser is not None
        due = [job for job in _later if job[0] <= now and not (paused and job[2])]
        if due:
            _later[:] = [job for job in _later if job not in due]
            for _, fn, _ in due:
                _run("later", fn)


# ---------------------------------------------------------------- places and enemies

def vec(x: float, y: float, z: float) -> Any:
    return unrealsdk.make_struct("Vector", X=x, Y=y, Z=z)


def loc(actor: Any) -> tuple[float, float, float]:
    v = actor.Location
    return (v.X, v.Y, v.Z)


dist = math.dist


def player_forward() -> tuple[float, float, float]:
    yaw = local_pc().Rotation.Yaw * math.pi / 32768
    return (math.cos(yaw), math.sin(yaw), 0.0)


def player_level() -> int:
    return max(1, int(local_pc().PlayerReplicationInfo.ExpLevel))


def enemies(radius: float) -> list[Any]:
    me = pawn()
    if me is None:
        return []
    here, out, seen = loc(me), [], set()
    p = me.WorldInfo.PawnList
    while p is not None and p._get_address() not in seen:
        seen.add(p._get_address())
        if is_a(p, "WillowAIPawn") and p.IsAliveAndWell() and dist(here, loc(p)) <= radius and me.IsEnemy(p):
            out.append(p)
        p = p.NextPawn
    return out


def bosslike(enemy: Any) -> bool:
    return bool(enemy.IsBoss())


def enemy_health_at(level: int) -> float:
    """Roughly what a regular bandit has at this level."""
    return 100.0 * 1.13 ** max(0, level - 1)


def emitter(path: str, at: tuple[float, float, float]) -> None:
    template, me = find("ParticleSystem", path), local_pc()
    if template is not None and me.WorldInfo.MyEmitterPool is not None:
        me.WorldInfo.MyEmitterPool.SpawnEmitter(template, vec(*at), unrealsdk.make_struct("Rotator"), None, None, 0, False, True)


SLAG = "GD_Amp.StatusEffect.Status_Amp"  # slag is "Amp" inside BL2
DOTS = ("GD_Shock.StatusEffect.Status_Shock", "GD_Incendiary.StatusEffect.Status_Incendiary", "GD_Corrosive.StatusEffect.Status_Corrosive")


def apply_status(target: Any, path: str, dps: float | None = None, duration: float | None = None) -> bool:
    kind, parts = find("StatusEffectDefinition", path), target.GetStatusEffectsComponent()
    if kind is None or parts is None:
        return False
    parts.ApplyStatusEffect(local_pc(), cls("WillowDmgSource_StatusEffect"), kind, None, None, False)
    if len(parts.ActiveStatusEffects):
        entry = parts.ActiveStatusEffects[len(parts.ActiveStatusEffects) - 1]
        if dps is not None:
            entry.DamagePerSecond = float(dps)
        if duration is not None:
            entry.Duration = float(duration)
    return True


def damage(target: Any, amount: float) -> None:
    """About this much over the next second, as a status effect: TakeDamage called from Python can hang BL2."""
    any(apply_status(target, status, dps=amount / 1.27, duration=1.0) for status in DOTS)


def weapons(who: Any) -> list[Any]:
    out, item = [], who.InvManager.InventoryChain if who is not None and who.InvManager is not None else None
    while item is not None and len(out) < 64:
        if is_a(item, "WillowWeapon"):
            out.append(item)
        item = item.Inventory
    return out


# ---------------------------------------------------------------- on screen, and is somebody playing

def say(text: str, title: str = "", secs: float = 4.0) -> None:
    show_hud_message(title or NAME, text, secs)


_menu: list[Any] = [0, True]   # the world last looked at, is it the main menu's


def playing() -> bool:
    """In a game with a character, not paused and not loading."""
    me = local_pc()
    world = me.WorldInfo if me is not None else None
    if world is None or world.Pauser is not None or me.PlayerSkillTree is None or me.Pawn is None:
        return False
    if world._get_address() != _menu[0]:
        _menu[:] = [world._get_address(), str(world.GetMapName(False)).lower() == "menumap"]
    return not _menu[1]


# ---------------------------------------------------------------- the other mods that make their own skill tree

def interactive() -> bool:
    """Oreo Interactive is running: it has this mode built in, and two of them on one character would mix up its skills."""
    if "oreo_interactive" not in sys.modules:
        return False
    return any(m.is_enabled and m.name.startswith("Oreo Interactive") for m in get_ordered_mod_list())


def _modes(me: str) -> list[Any]:
    """The state part of our other modes that are installed and enabled."""
    out = []
    for name in ("hunter_shift", "randomized_vault_hunter"):
        package = sys.modules.get(name)
        if name != me and package is not None and getattr(getattr(package, "mod", None), "is_enabled", False):
            out.append(sys.modules[name + ".state"])
    return out


def others_aside(pc: Any, me: str) -> None:
    """One mode at a time: the others give the normal character back before this one takes a copy of it."""
    for mode in _modes(me):
        if mode.is_on():
            mode.turn_off(pc)
    second = sys.modules.get("oreo_dual_class.state")
    if second is not None:
        second.step_aside()


def taken(pc: Any, me: str) -> bool:
    """Another mode has this character, or is about to put itself back on."""
    return any((mode.entry(pc) or {}).get("on") for mode in _modes(me))
