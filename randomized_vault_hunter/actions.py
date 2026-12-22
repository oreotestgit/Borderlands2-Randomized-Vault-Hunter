"""
A random hunter's action skill on every press of the action skill key, whatever class is played.

How it works: the engine asks PlayerSkillTree.GetActionSkill() for "the" action skill everywhere (start, end, HUD, dying),
and that is the skill row FirstSkillTypeIndex[ACTION] points at. So the other hunters' action skills get a row of their own
in the live tree, and picking one is moving that number. What the engine takes from the played class instead (the HUD
clip, the cooldown pool, the controls) is switched along with it. Nothing changes while a skill is running.
"""

from __future__ import annotations

import random
import time
from typing import Any

import unrealsdk
from mods_base import hook
from unrealsdk import logging
from unrealsdk.hooks import Block, Type
from unrealsdk.unreal import UObject

from . import engine as core
from . import engine as game
from . import engine as c
from . import tree

KEEP = 0x4000  # RF_Standalone: not garbage collected
TYPE = 1       # ESkillType.SKILL_TYPE_Action
PC = "WillowGame.WillowPlayerController:"
HOOK_ID = "random_vault_actions"
QUIET_S = 2.0  # F ends a skill only when it was left alone this long: mashing it never does

# the cooldown pool, HUD name id, player class and input context selector of each hunter
_SETUP: dict[str, tuple[str, str, str, str]] = {
    "maya": ("D_Resourcepools.PlayerPools.ActiveSkillCooldownPool_Siren", "GD_PlayerNameId.Siren",
             "GD_Siren.Character.CharClass_Siren", "SirenInputContextSelector"),
    "salvador": ("D_Resourcepools.PlayerPools.ActiveSkillCooldownPool_Mercenary", "GD_PlayerNameId.Mercenary",
                 "GD_Mercenary.Character.CharClass_Mercenary", "MercenaryInputContextSelector"),
    "zero": ("D_Resourcepools.PlayerPools.ActiveSkillCooldownPool_Assassin", "GD_PlayerNameId.Assassin",
             "GD_Assassin.Character.CharClass_Assassin", "AssassinInputContextSelector"),
    "axton": ("D_Resourcepools.PlayerPools.ActiveSkillCooldownPool_Soldier", "GD_PlayerNameId.Soldier",
              "GD_Soldier.Character.CharClass_Soldier", "DefaultInputContextSelector"),
    # not Gaige's own selector: her context has no action skill key while Deathtrap is out, so he couldn't be sent away
    "gaige": ("GD_Tulip_Mechromancer_Skills.Action.Pool_DeathTrapCoolDown", "GD_TulipPackageDef.PlayerNameId.Mechromancer",
              "GD_Tulip_Mechromancer.Character.CharClass_Mechromancer", "DefaultInputContextSelector"),
    "krieg": ("GD_Lilac_SkillsBase.ActionSkill.ActiveSkillCooldownPool_Psycho", "GD_LilacPackageDef.PlayerNameId.LilacPlayerClass",
              "GD_Lilac_PlayerClass.Character.CharClass_LilacPlayerClass", "PsychoInputContextSelector"),
}
ENDS_ON_PRESS = ("salvador", "axton", "gaige", "krieg")

_on = [False]
_adding = [False]           # our own PlayerSkillTree.Initialize
_recent: list[str] = []     # the last hunters, newest last
_next: list[str | None] = [None]
_pressed = [0.0]            # the last press or start
_once: list[float] = []     # a forced use with the mode off: how far the own cooldown was (0-1), put back after it
_hud: dict[str, dict[str, Any]] = {}       # name id path -> its own HUD values
_contexts: dict[str, int] = {}             # player class path -> how many input contexts it has itself


def _find(cls: str, path: str) -> Any:
    try:
        return unrealsdk.find_object(cls, path)
    except ValueError:
        return None


# ---------------------------------------------------------------- which one is selected

def _skill(hunter: str) -> Any:
    return _find("SkillDefinition", tree.HUNTERS[hunter].action)


def _own(pc: Any) -> str | None:
    h = tree.hunter_of(pc)
    return h.key if h else None


def current(pc: Any) -> str | None:
    """The hunter whose action skill the engine uses now."""
    t = pc.PlayerSkillTree if pc is not None else None
    skill = t.GetActionSkill() if t is not None else None
    path = skill._path_name() if skill is not None else None
    return next((k for k, h in tree.HUNTERS.items() if h.action == path), None)


def running(pc: Any) -> bool:
    """An action skill is active right now."""
    t = pc.PlayerSkillTree
    skill = t.GetActionSkill() if t is not None else None
    return skill is not None and bool(pc.GetSkillManager().IsSkillActive(pc, skill))


def _rows(pc: Any) -> dict[str, int]:
    """Where each hunter's action skill is in the live tree: they all sit in the root branch, so among the first rows."""
    skills = pc.PlayerSkillTree.Skills
    paths = {h.action: k for k, h in tree.HUNTERS.items()}
    out: dict[str, int] = {}
    for i in range(min(len(tree.HUNTERS), len(skills))):
        d = skills[i].Definition
        k = paths.get(d._path_name()) if d is not None else None
        if k is not None:
            out[k] = i
    return out


def add_rows(pc: Any) -> dict[str, int]:
    """
    All six action skills in the live tree. The tree is built again from the branches it has (only Initialize fills its
    lookup map), with the same grades. Initialize switches every running passive off, so they are started again right
    after: with the mode on this happens when it's switched on and on every new map (_sync), not at the first press.
    """
    rows = _rows(pc)
    if len(rows) == len(tree.HUNTERS):
        return rows
    h = tree.hunter_of(pc)
    if h is None:
        return rows
    tree.load_all()
    t = pc.PlayerSkillTree
    root = _find("SkillTreeBranchDefinition", h.root)
    grades = [(r.Definition, int(r.Grade)) for r in t.Skills if r.Definition is not None and r.Grade > 0]
    branches = [b.Definition for b in t.Branches if b.Definition is not None and b.Definition != root]
    children = list(root.Children)
    own = _skill(h.key)
    # Krieg's helpers come with a grade and Initialize starts them: they already run, don't start them twice
    given = [(r.Definition, r.Definition.DefaultStartingGrade) for r in t.Skills
             if r.Definition is not None and r.Definition.DefaultStartingGrade > 0]
    _adding[0] = True
    try:
        for skill, _ in given:
            skill.DefaultStartingGrade = 0
        root.Children = branches
        root.Tiers[0].Skills = [own, *(_skill(k) for k in tree.HUNTERS if k != h.key)]
        for part in (t.Branches, t.Tiers, t.Skills):
            part.clear()
        t.bInitialized = False
        t.Initialize(_find("SkillTreeDefinition", h.tree))
    finally:
        root.Children = children
        root.Tiers[0].Skills = [own]
        for skill, grade in given:
            skill.DefaultStartingGrade = grade
        _adding[0] = False
    for skill, grade in grades:
        t.SetSkillGrade(skill, grade)
    tree._wake_soon(pc)  # noqa: SLF001
    return _rows(pc)


def select(pc: Any, hunter: str) -> None:
    """Make this hunter's action skill the character's. Not while one is running."""
    tree.load_all()
    t = pc.PlayerSkillTree
    rows = add_rows(pc)
    row, own = rows[hunter], _own(pc)
    for k, i in rows.items():
        if k != own:
            t.Skills[i].Grade = 1 if k == hunter else 0  # the HUD hides an action skill without a point (tree.py doesn't count it)
    first = list(t.FirstSkillTypeIndex)
    first[TYPE] = row
    t.FirstSkillTypeIndex = tuple(first)
    _set_pool(pc, hunter)
    _set_hud(pc, hunter)
    _set_controls(pc, hunter)


# ---------------------------------------------------------------- what comes from the class: cooldown, HUD, controls

def _pin(obj: Any) -> Any:
    if obj is not None:
        obj.ObjectFlags |= KEEP
    return obj


def _set_pool(pc: Any, hunter: str) -> None:
    """The hunter's own cooldown time (Krieg's pool even drains by itself in a different way)."""
    pool = pc.SkillCooldownPool.Data
    want = _pin(_find("ResourcePoolDefinition", _SETUP[hunter][0]))
    if pool is None or want is None or pool.Definition == want:
        return
    left = pool.GetCurrentValue()
    pool.Definition = want
    pool.CalculateBaseValues(False)
    pool.SetCurrentValue(min(left, pool.MaxValue))


def _hud_fields(name_id: Any) -> dict[str, Any]:
    out = {f.Name: getattr(name_id, f.Name) for f in name_id.Class._properties() if f.Name.startswith("GFxActionSkill")}
    for value in out.values():
        if isinstance(value, UObject):
            _pin(value)  # the clips, once their own name id points at another hunter's
    return out


def _set_hud(pc: Any, hunter: str) -> None:
    """Icon, bar and the clip on the HUD (Zer0's whole AssassinView) come from the character's name id."""
    mine = pc.PlayerReplicationInfo.CharacterNameIdDef
    theirs = _pin(_find("PlayerNameIdentifierDefinition", _SETUP[hunter][1]))
    if mine is None or theirs is None:
        return
    for d in (mine, theirs):  # the values as shipped, before anything of ours is written into them
        _hud.setdefault(d._path_name(), _hud_fields(d))
    for name, value in _hud[theirs._path_name()].items():
        setattr(mine, name, value)
    movie = _movie(pc)
    if movie is not None:
        movie.UpdateActionSkillPortrait()


def _movie(pc: Any) -> Any:
    return pc.myHUD.GetHUDMovie() if pc.myHUD is not None else None


def _set_controls(pc: Any, hunter: str) -> None:
    """Zer0's Execute and Krieg's axe have key sets of their own."""
    mine = pc.PlayerClass
    theirs = _find("PlayerClassDefinition", _SETUP[hunter][2])
    if theirs is not None and theirs != mine:
        _contexts.setdefault(mine._path_name(), len(mine.InputContexts))
        have = {str(x.ContextName) for x in mine.InputContexts}
        for x in theirs.InputContexts:
            if str(x.ContextName) not in have:
                mine.InputContexts.append(x)
    name = _SETUP[hunter][3]
    if pc.InputContextSelector is None or pc.InputContextSelector.Class.Name != name:
        pc.InputContextSelector = unrealsdk.construct_object(name, pc)
        pc.UpdateInputContext()


# ---------------------------------------------------------------- picking

def _target(pc: Any) -> bool:
    """Something in the crosshair that can be Phaselocked."""
    enemy = pc.GetPawnAutoAimTarget()
    return enemy is not None and enemy.IsAliveAndWell() and pc.Pawn.IsEnemy(enemy)


def _candidates(pc: Any) -> list[str]:
    """Every hunter that makes sense right now in random order, the last two at the end, the last one never."""
    keys = [k for k in tree.HUNTERS if k != (_recent[-1] if _recent else None)]
    if "maya" in keys and not _target(pc):
        keys.remove("maya")
    if "salvador" in keys and len(c.weapons(pc.Pawn)) < 2:
        keys.remove("salvador")
    random.shuffle(keys)
    keys.sort(key=lambda k: k in _recent[-2:])
    return keys


def next_hunter(pc: Any = None) -> str:
    """Who is next (kept until it's used; if it can't start at that moment another one does)."""
    if _next[0] is None:
        keys = [k for k in tree.HUNTERS if k not in _recent[-2:]]
        _next[0] = random.choice(keys)
    return _next[0]


# Never call SkillEffectManager.ActivateSkill / DeactivateSkill (or ServerDeactivateSkill) from Python: starting and ending an
# action skill starts and ends others, so they re-enter themselves, which hangs the game when the outer call came from here.
# ServerStartActionSkill isn't called by anything inside, and both starts and (bCanBeToggledOff) ends the action skill.

def _server_start(pc: Any, target: Any, toggle: bool) -> None:
    skill = pc.PlayerSkillTree.GetActionSkill()
    before = skill.bCanBeToggledOff
    try:
        skill.bCanBeToggledOff = toggle
        pc.ServerStartActionSkill(target)
    finally:
        skill.bCanBeToggledOff = before


def _start(pc: Any, hunter: str) -> bool:
    """Start it the way the key does. False if the engine didn't let it (a menu, throwing a grenade, a constraint...)."""
    select(pc, hunter)
    _server_start(pc, pc.GetPawnAutoAimTarget(), False)
    if not running(pc):
        return False
    _pressed[0] = time.monotonic()
    _recent.append(hunter)
    del _recent[:-2]
    _next[0] = None
    return True


def pick(pc: Any) -> str | None:
    """Start a random hunter's action skill (no cooldown check). Returns who it was."""
    before = current(pc)
    keys = _candidates(pc)
    if _next[0] in keys:
        keys.remove(_next[0])
        keys.insert(0, _next[0])
    for k in keys:
        if _start(pc, k):
            return k
    if before:
        select(pc, before)
    return None


def _begin(hunter: str | None, tries: int = 12) -> str | None:
    """
    Start this hunter's (None: a random one's). For a moment nothing can start (the gun coming back after the Rampage,
    a ladder...): keep trying for two seconds, a press is never lost without a word in the log.
    """
    pc = game.pc()
    if not _ready(pc) or running(pc):
        return None
    who = None
    if tries == 0 or not c.is_a(pc.Pawn.Weapon, "WillowBuzzaxeWeapon"):  # the gun first, or Gunzerking would hold the axe
        who = pick(pc) if hunter is None else (hunter if _start(pc, hunter) else None)
    if who is None and tries > 0:
        c.later(0.15, lambda: _begin(hunter, tries - 1))
    elif who is None:
        gun = pc.Pawn.Weapon
        logging.warning(f"[Randomized Vault Hunter] no action skill could start ({hunter or 'random'}): moving {pc.Pawn.Physics}, "
                        f"weapon {gun.GetStateName() if gun is not None else None}, controls {pc.PlayerInput.CurrentInputContextName}")
    return who


def end(pc: Any) -> None:
    """End the running action skill early."""
    if running(pc):
        _server_start(pc, None, True)


def _ready(pc: Any) -> bool:
    return pc is not None and pc.PlayerSkillTree is not None and c.is_a(pc.Pawn, "WillowPlayerPawn") and not pc.Pawn.IsInjured()


def use(pc: Any, hunter: str | None = None) -> str | None:
    """
    Now, cooldown or not: this hunter's action skill, or a random one. Returns who it was, None if it can't start yet (it is
    tried again for two seconds) or not at all (in a vehicle, down).
    With the mode off the character's own action skill, with the cooldown it had, comes back when it's over.
    """
    if not _ready(pc):
        return None
    pool = pc.SkillCooldownPool.Data
    if running(pc):
        end(pc)
    if not _on[0] and not _once:
        _once.append(pool.GetCurrentValue() / max(pool.MaxValue, 1.0))
        _follow(True)
    pc.ResetSkillCooldown()
    who = _begin(hunter)
    if _once:
        c.later(2.5, _back)
    return who


def _back() -> None:
    """After a forced use with the mode off: the own one again, once the skill is over."""
    pc = game.pc()
    if _on[0] or not _once:
        _once.clear()
        return
    if pc is None or pc.PlayerSkillTree is None or pc.Pawn is None or running(pc):
        c.later(1.0, _back)
        return
    restore(pc)
    pool = pc.SkillCooldownPool.Data
    pool.SetCurrentValue(_once.pop() * pool.MaxValue)
    _follow(False)


def restore(pc: Any) -> None:
    """The character's own action skill, HUD, cooldown and controls again (a running skill ends first)."""
    own = _own(pc) if pc is not None and pc.PlayerSkillTree is not None else None
    if own is None:
        return
    if running(pc):
        end(pc)
    if current(pc) != own or _contexts:
        select(pc, own)
    mine = pc.PlayerClass
    keep = _contexts.pop(mine._path_name(), None)
    while keep is not None and len(mine.InputContexts) > keep:
        mine.InputContexts.pop()
    pc.InputContextSelector = None  # the engine makes the class's own again
    pc.UpdateInputContext()


def _sync() -> None:
    """
    The tree was made new (points handed back, a map change): it only knows the character's own action skill. Point the
    engine at the running one again, or make HUD, cooldown and controls fit the own one.
    """
    _synced[0] = False
    pc = game.pc()
    if pc is None or pc.PlayerSkillTree is None or not (_on[0] or _once):
        return
    own = _own(pc)
    busy = c.is_a(pc.Pawn, "WillowPlayerPawn") and pc.Pawn.IsActionSkillRunning()
    who = _recent[-1] if busy and _recent else own
    if who == own and _on[0] and _recent and tree.HUNTERS[own].action not in tree.grades(pc):
        who = next_hunter()  # points just handed back, the own one's too: the HUD would show nothing
    if who:
        select(pc, who)


_synced = [False]  # one is on its way


def _sync_soon() -> None:
    if not _synced[0]:
        _synced[0] = True
        c.later(0.0, _sync)


@hook("WillowGame.PlayerSkillTree:Initialize", Type.POST)
def _on_tree(*_: Any) -> None:
    if not _adding[0]:
        _sync_soon()


@hook(PC + "ServerPurchaseSkillTreeReset", Type.POST)
def _on_refund(*_: Any) -> None:
    _sync_soon()


_hidden: list[str] = []  # the borrowed action skill while a save is being made


@hook(PC + "GeneratePlayerSaveGame", Type.PRE)
def _on_save(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """The save counts every point in the tree against the level: the borrowed action skill's isn't one."""
    _hidden.clear()
    if obj != game.pc() or obj.PlayerSkillTree is None:
        return
    own = _own(obj)
    for k, i in _rows(obj).items():
        row = obj.PlayerSkillTree.Skills[i]
        if k != own and row.Grade > 0:
            row.Grade = 0
            _hidden.append(k)


@hook(PC + "GeneratePlayerSaveGame", Type.POST)
def _on_saved(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    if _hidden:
        rows = _rows(obj)
        for k in _hidden:
            if k in rows:
                obj.PlayerSkillTree.Skills[rows[k]].Grade = 1
        _hidden.clear()


def _new_world(*_: Any) -> None:
    """A map change drops c.later's jobs, and what was running is gone."""
    _synced[0] = False
    if _once:
        c.later(1.0, _back)


def _follow(on: bool) -> None:
    if on:
        for h in (_on_tree, _on_refund, _on_save, _on_saved):
            h.enable()
        core.world_changed[HOOK_ID] = _new_world
    else:
        for h in (_on_tree, _on_refund, _on_save, _on_saved):
            h.disable()
        core.world_changed.pop(HOOK_ID, None)


# ---------------------------------------------------------------- the key

@hook(PC + "StartActionSkill", Type.PRE)
def _on_key(obj: Any, _args: Any, _ret: Any, _func: Any) -> Any:
    if obj != game.pc() or obj.PlayerSkillTree is None:
        return None
    try:
        return _press(obj)
    except Exception as exc:  # noqa: BLE001 - the key must keep working
        logging.error(f"[Randomized Vault Hunter] random action skill: {exc!r}")
        return None


def _press(pc: Any) -> Any:
    if not _ready(pc):
        return Block if current(pc) != _own(pc) else None  # in a vehicle or down: the game's own rules, for the own one only
    quiet = time.monotonic() - _pressed[0] > QUIET_S
    _pressed[0] = time.monotonic()
    if running(pc):
        who = current(pc)
        if who == "axton" and _second_turret(pc):
            return None
        if who in ENDS_ON_PRESS:
            if quiet:
                end(pc)
            return Block
        return None
    if pc.IsActionSkillOnCooldown():
        if pc.SkillCooldownPool.Data.ConsumptionRate > 0:
            return None
        pc.ResetSkillCooldown()  # not running and not counting down either: it would never be ready again
    _begin(None)
    return Block


def _second_turret(pc: Any) -> bool:
    """Gemini: the second turret is still to be thrown, that comes before taking them back."""
    run = pc.Pawn.MyActionSkill
    if not c.is_a(run, "ScorpioActionSkill") or run.GeminiSpawnedActor is not None or run.GeminiSkill is None:
        return False
    return bool(pc.GetSkillManager().IsSkillActive(pc, run.GeminiSkill))


def enable() -> None:
    _on[0] = True
    _once.clear()
    _on_key.enable()
    _follow(True)
    _sync_soon()


def disable() -> None:
    _on[0] = False
    _synced[0] = False
    _once.clear()
    _on_key.disable()
    _follow(False)
    restore(game.pc())
