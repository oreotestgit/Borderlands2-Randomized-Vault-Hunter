"""
Randomized Vault Hunter: which characters have it on, their randomized build, and the skill points.

The character's REAL build never leaves the save file. While the mode is on, every save the game writes gets the real
skills and points back (_on_generate), and the randomized build goes to settings/randomized_vault_hunter_builds.json, keyed by the
save's own guid. So turning it off, or removing the mod, gives the normal character back.

Points are worked out, not counted: (level - 4) * points per level - what's spent. Level ups, respecs and the game's
own byte-sized point messages (they wrap above 255) can't drift them.
"""

from __future__ import annotations

import json
import time
from typing import Any

import unrealsdk
from mods_base import SETTINGS_DIR, hook
from unrealsdk import logging
from unrealsdk.hooks import Type

from . import engine as game
from . import engine

FILE = SETTINGS_DIR / "randomized_vault_hunter_builds.json"
FIRST_LEVEL = 4  # the first skill point comes at level 5
PC = "WillowGame.WillowPlayerController:"

_data: dict[str, dict[str, Any]] = {}
_loaded = [False]
_active = [""]  # guid of the character the mode is applied to right now
_pending = [0.0]  # when to look at the character again (0 = nothing to do)
_want: list[bool | None] = [None]  # what the settings' switch asked for
_busy = [False]  # our own calls: don't react to them


def _st(key: str, default: Any) -> Any:
    from . import settings

    return settings.get(key, default)


def _load() -> None:
    if _loaded[0]:
        return
    _loaded[0] = True
    try:
        _data.update(json.loads(FILE.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        logging.error(f"[Randomized Vault Hunter] vault hunter builds couldn't be read, kept as .bad: {exc!r}")
        try:
            FILE.replace(FILE.with_suffix(".bad"))
        except OSError:
            pass


def _store() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_data, indent=1), encoding="utf-8")
        tmp.replace(FILE)
    except OSError as exc:
        logging.error(f"[Randomized Vault Hunter] vault hunter build not written: {exc!r}")


def _guid(save: Any) -> str:
    g = save.SaveGuid
    return "-".join(f"{int(v) & 0xFFFFFFFF:08x}" for v in (g.A, g.B, g.C, g.D))


def guid(pc: Any) -> str:
    save = pc.GetCachedSaveGame()
    return _guid(save) if save is not None else ""


def entry(pc: Any) -> dict[str, Any] | None:
    _load()
    return _data.get(guid(pc))


def is_on() -> bool:
    """The mode is running on the character being played."""
    return bool(_active[0])


# ---------------------------------------------------------------- points

def per_level() -> int:
    return max(1, int(_st("rando.vh_points", 2)))


def total_points(pc: Any) -> int:
    return max(0, int(pc.PlayerReplicationInfo.ExpLevel) - FIRST_LEVEL) * per_level()


def _spent(pc: Any) -> int:
    """Points in the trees. Krieg's hidden helper skills come free."""
    from . import tree

    free = {p for paths in tree.HELPERS.values() for p in paths}
    return sum(g for path, g in tree.grades(pc).items() if path not in free)


def refresh_points(pc: Any) -> None:
    if is_on():
        pc.PlayerReplicationInfo.GeneralSkillPoints = max(0, total_points(pc) - _spent(pc))


def refund(pc: Any) -> int:
    """Every point of the mode back to spend again. How many that was."""
    from . import tree

    before = int(pc.PlayerReplicationInfo.GeneralSkillPoints)
    tree.set_grades(pc, {})
    refresh_points(pc)
    return max(0, int(pc.PlayerReplicationInfo.GeneralSkillPoints) - before)


# ---------------------------------------------------------------- on / off

def parts() -> list[Any]:
    """What turning the mode on enables, in order (off goes backwards)."""
    from . import actions, coms, links, visuals

    return [visuals, actions, links, coms]


def _real_build(pc: Any) -> dict[str, Any]:
    """The character's own build. A borrowed action skill (it has a point while it runs) isn't part of it."""
    from . import tree

    own = tree.hunter_of(pc)
    lent = {h.action for h in tree.HUNTERS.values()} - {own.action if own else ""}
    return {
        "level": int(pc.PlayerReplicationInfo.ExpLevel),
        "points": int(pc.PlayerReplicationInfo.GeneralSkillPoints),
        "skills": [[s.Definition._path_name(), int(s.Grade)] for s in pc.PlayerSkillTree.Skills
                   if s.Definition and s.Grade > 0 and s.Definition._path_name() not in lent],
    }


def _real_points(e: dict[str, Any], level: int) -> int:
    """The real build's unspent points, with the levels gained while the mode was on."""
    real = e["real"]
    return real["points"] + max(0, max(level, FIRST_LEVEL) - max(real["level"], FIRST_LEVEL))


def turn_on(pc: Any) -> None:
    """The mode for this character, until turned off (it comes back by itself every time it's loaded)."""
    from . import tree

    lost = is_on() and not tree.is_applied(pc)  # on, but something put the class's own tree back
    if is_on() and not lost:
        return
    key = guid(pc)
    if not key:
        raise RuntimeError("no character loaded")
    if engine.interactive():
        raise RuntimeError("Oreo Interactive is on: it has the Randomized Vault Hunter built in")
    engine.others_aside(pc, __package__)
    _load()
    old = _data.get(key) or {}
    if tree.is_applied(pc) and "real" not in old:
        tree.restore(pc)  # ours without a record of the real build: start from the class's own tree
    real = old["real"] if (lost or tree.is_applied(pc)) and "real" in old else _real_build(pc)  # never mistake ours for the real one
    _data[key] = {"on": True, "real": real, "grades": old.get("grades", {})}
    _store()  # the real build is on disk before anything is touched
    _busy[0] = True
    try:
        tree.apply(pc)
        tree.set_grades(pc, _fits(pc, _data[key]["grades"]))
        _active[0] = key
        for part in parts():
            try:
                part.enable()
            except Exception as exc:  # noqa: BLE001 - one part failing must not take the others with it
                logging.error(f"[Randomized Vault Hunter] vault hunter: {part.__name__}: {exc!r}")
    finally:
        _busy[0] = False
    refresh_points(pc)


def turn_off(pc: Any) -> None:
    from . import tree

    if not is_on():
        return
    e = _data.get(_active[0])
    _busy[0] = True
    try:
        if e:
            if tree.is_applied(pc):  # else this isn't the build: keep the one we have
                e["grades"] = tree.grades(pc)
            e["on"] = False
        for part in reversed(parts()):
            try:
                part.disable()
            except Exception as exc:  # noqa: BLE001 - the real character comes back whatever happens
                logging.error(f"[Randomized Vault Hunter] vault hunter off: {part.__name__}: {exc!r}")
        tree.restore(pc)
        if e:
            tree.set_grades(pc, dict(e["real"]["skills"]))
            pc.PlayerReplicationInfo.GeneralSkillPoints = _real_points(e, int(pc.PlayerReplicationInfo.ExpLevel))
    finally:
        _busy[0] = False
        _active[0] = ""
    _store()


def _fits(pc: Any, grades: dict[str, int]) -> dict[str, int]:
    """The stored build, or nothing (all points back to spend) when it costs more than this level has."""
    from . import tree

    free = {p for paths in tree.HELPERS.values() for p in paths}
    return grades if sum(int(g) for p, g in grades.items() if p not in free) <= total_points(pc) else {}


# ---------------------------------------------------------------- following the game

@hook(PC + "ApplySkillSaveGameData", Type.POST)
def _on_apply(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """A character's skills were just read from its save (loading in, every map change): put ours back a moment later."""
    if not _busy[0] and obj == game.pc():
        _active[0] = ""
        _pending[0] = time.monotonic() + 0.3


@hook(PC + "GeneratePlayerSaveGame", Type.POST)
def _on_generate(obj: Any, _args: Any, ret: Any, _func: Any) -> None:
    """The game made a save: the real build goes in, ours goes to our own file."""
    from . import tree

    if ret is None or obj != game.pc():
        return
    e = _data.get(_active[0])
    if e is None:  # mode off: a borrowed action skill never goes into the save
        cls = ret.PlayerClassDefinition   # the save's class, not the one being played: with Hunter Shift on they differ
        own = next((h for h in tree.HUNTERS.values() if cls is not None and h.tree == cls.SkillTreePath), None)
        lent = {h.action for h in tree.HUNTERS.values()} - {own.action if own else ""}
        data = ret.SkillData
        for i in range(len(data) - 1, -1, -1) if own is not None else ():
            # in place: a filtered list assigned back holds references into the same array and empties entries
            d = data[i].SkillDefinition
            if d is not None and d._path_name() in lent:
                del data[i]
        return
    if tree.is_applied(obj):  # a save made before our trees are back must not replace the stored build
        e["grades"] = tree.grades(obj)
    skills = []
    for path, grade in e["real"]["skills"]:
        s = unrealsdk.make_struct("SkillSaveGameData", SkillDefinition=unrealsdk.find_object("SkillDefinition", path), Grade=grade)
        skills.append(s)
    ret.SkillData = skills
    ret.GeneralSkillPoints = _real_points(e, int(ret.ExpLevel))
    _store()


@hook(PC + "OnExpLevelChange", Type.POST)
def _on_level(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    if is_on() and obj == game.pc():
        _pending[0] = time.monotonic() + 0.2


@hook(PC + "ServerUpgradeSkill", Type.POST)
def _on_upgrade(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    if is_on() and not _busy[0] and obj == game.pc():
        refresh_points(obj)


def poke() -> None:
    """Look at the character again soon (points per level changed)."""
    _pending[0] = time.monotonic() + 0.1


def want(on: bool) -> None:
    """The settings' switch: applied on the game thread, once in game."""
    _want[0] = on
    poke()


def shutdown() -> None:
    """The mod is being turned off: the real character back (the mode stays remembered for when it's on again)."""
    pc = game.pc()
    key = _active[0]
    if pc is None or not key:
        return
    try:
        turn_off(pc)
        _data[key]["on"] = True
        _store()
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] vault hunter off: {exc!r}")


HOOKS = (_on_apply, _on_generate, _on_level, _on_upgrade)  # a points refund: see tree.py


def tick(gate: str | None) -> None:
    """Once a frame: one comparison unless something is waiting."""
    if not _pending[0] or gate is not None or time.monotonic() < _pending[0]:
        return
    from . import tree

    _pending[0] = 0.0
    pc = game.pc()
    if pc is None:
        return
    try:
        want_, _want[0] = _want[0], None
        if want_ is not None and want_ != is_on():
            try:
                (turn_on if want_ else turn_off)(pc)
            except RuntimeError as exc:
                engine.say(str(exc))
        elif is_on():
            tree.open_branches(pc)  # level 5 just now: its point comes off then, not at the next load when all may be spent
            if _spent(pc) > total_points(pc):  # fewer points per level than before: hand them all back to spend again
                tree.set_grades(pc, {})
            refresh_points(pc)
        else:
            if engine.interactive() or engine.taken(pc, __package__):   # another mode has this character (or is about to)
                return
            e = entry(pc)
            if e["on"] if e else (_st("rando.vh_new", False) and int(pc.PlayerReplicationInfo.ExpLevel) <= 1):
                turn_on(pc)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] vault hunter: {exc!r}")

