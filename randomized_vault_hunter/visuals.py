"""
First-person arms for another hunter's action skill: Gunzerking's second gun and the Buzz Axe Rampage on every hunter
(and the gestures of the other skills).

All six hunters' arms have the same skeleton; what the others lack is data. While an action skill runs, the played
hunter's body class borrows from the skill's own hunter: the arms' animation tree (Salvador's has the mirrored left
side), the sockets (his "OffHandWeapon"), the animation sets and the weapon holds (which animation a reload, a shot or
an axe swing plays). The arms' mesh and skin stay the character's own. Everything goes back when the skill ends.
"""

from __future__ import annotations

import time
from typing import Any

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Type, add_hook, has_hook, remove_hook
from unrealsdk.unreal import WeakPointer

from . import engine as core
from . import engine as game

KEEP = 0x4000  # not garbage collected
HOOK_ID = "random_vault_visuals"
AXE_ID = HOOK_ID + "_axe"
AXE = 0.9  # seconds an axe that isn't wanted anymore gets to go away by itself
START = "WillowGame.ActionSkill:OnActionSkillStarted"  # every action skill class calls the first at its start, the second at its end
END = "WillowGame.ActionSkill:OnActionSkillEnded"
BACK = 0.35  # seconds after the end before the own arms are back (Salvador's left one needs 0.1 to go down)

# hunter: package, body class, pawn (its third-person body)
BODIES = {
    "maya": ("GD_Siren_Streaming_SF", "GD_Siren_Streaming.BodyClass_Siren", "GD_Siren_Streaming.Pawn_Siren"),
    "salvador": ("GD_Mercenary_Streaming_SF", "GD_Mercenary_Streaming.BodyClass_Mercenary",
                 "GD_Mercenary_Streaming.Pawn_Mercenary"),
    "zero": ("GD_Assassin_Streaming_SF", "GD_Assassin_Streaming.BodyClass_Assassin",
             "GD_Assassin_Streaming.Pawn_Assassin"),
    "axton": ("GD_Soldier_Streaming_SF", "GD_Soldier_Streaming.BodyClass_Soldier", "GD_Soldier_Streaming.Pawn_Soldier"),
    "gaige": ("GD_Tulip_Mechro_Streaming_SF", "GD_Tulip_Mechro_Streaming.BodyClass_Mechromancer",
              "GD_Tulip_Mechro_Streaming.Pawn_Mechromancer"),
    "krieg": ("GD_Lilac_Psycho_Streaming_SF", "GD_Lilac_Psycho_Streaming.BodyClass_LilacPlayerClass",
              "GD_Lilac_Psycho_Streaming.Pawn_LilacPlayerClass"),
}
SKILL_CLASSES = {
    "LiftActionSkill": "maya", "DualWieldActionSkill": "salvador", "ExecuteActionSkill": "zero",
    "ScorpioActionSkill": "axton", "DeathtrapActionSkill": "gaige", "BuzzaxeActionSkill": "krieg",
}

_undo: list[tuple[Any, str, Any]] = []      # (weak object, field, its own value), oldest first
_kept: list[Any] = []                       # weak: own data nothing points to while something else is borrowed
_lent = [""]                                # whose arms are on
_skill: list[Any] = [None]                  # weak: the running action skill they are on for
_trees: dict[str, Any] = {}                 # "arms" / "body": weak own animation tree templates


# ---------------------------------------------------------------- finding things

def _find(cls: str, path: str) -> Any:
    try:
        return unrealsdk.find_object(cls, path)
    except ValueError:
        return None


def _body(hunter: str) -> Any:
    """That hunter's body class, loaded and kept (with it: arms, animations, weapon holds)."""
    package, path, pawn_path = BODIES[hunter]
    body, pawn = _find("BodyClassDefinition", path), _find("WillowPlayerPawn", pawn_path)
    if body is None or pawn is None:
        unrealsdk.load_package(package)
        body, pawn = _find("BodyClassDefinition", path), _find("WillowPlayerPawn", pawn_path)
    for o in (body, pawn):
        if o is not None:
            o.ObjectFlags |= KEEP
    return body


def hunter_of(pawn: Any) -> str:
    """Which hunter's body this pawn has."""
    path = pawn.BodyClass._path_name() if pawn is not None and pawn.BodyClass is not None else ""
    return next((k for k, b in BODIES.items() if b[1] == path), "")


def _pawn(pc: Any) -> Any:
    pawn = game._driver(pc.Pawn) if pc is not None else None  # noqa: SLF001 - the own pawn, also while driving
    return pawn if pawn is not None and pawn.Class.Name == "WillowPlayerPawn" else None


# ---------------------------------------------------------------- borrowing

def _swap(obj: Any, field: str, value: Any) -> None:
    """obj.field = value, remembering its own. What only this field pointed to is kept from the garbage collector."""
    own = getattr(obj, field)
    is_list = isinstance(value, list)
    objs = list(own) if is_list else [own]
    refs = []
    for o in objs:
        if hasattr(o, "ObjectFlags"):
            if not int(o.ObjectFlags) & KEEP and "TheWorld" not in o._path_name():
                o.ObjectFlags |= KEEP
                _kept.append(WeakPointer(o))
            refs.append(WeakPointer(o))
        else:
            refs.append(o)
    _undo.append((WeakPointer(obj), field, refs if is_list else refs[0]))
    setattr(obj, field, value)


def _take_back() -> None:
    while _undo:
        ptr, field, own = _undo.pop()
        obj = ptr()
        if obj is None:
            continue
        get = lambda r: r() if isinstance(r, WeakPointer) else r  # noqa: E731
        try:
            setattr(obj, field, [v for v in map(get, own) if v is not None] if isinstance(own, list) else get(own))
        except Exception as exc:  # noqa: BLE001
            logging.warning(f"[Randomized Vault Hunter] vault arms: {field} not restored: {exc!r}")
    for ptr in _kept:
        obj = ptr()
        if obj is not None:
            obj.ObjectFlags = int(obj.ObjectFlags) & ~KEEP
    _kept.clear()


def _sockets(mine: Any, theirs: Any) -> None:
    have = {s.SocketName for s in mine.Sockets if s is not None}
    new = [s for s in theirs.Sockets if s is not None and s.SocketName not in have]
    if new:
        _swap(mine, "Sockets", [*mine.Sockets, *new])


def _mirror(arms: Any, theirs: Any) -> None:
    """Salvador's tree mirrors the right arm to the left: that needs the mesh's table of left/right bones."""
    mesh = arms.SkeletalMesh
    if len(mesh.SkelMirrorTable):
        return  # everyone but Krieg
    names = [str(n) for n in arms.GetBoneNames([])[1]]
    other = {"L_": "R_", "R_": "L_"}
    index = {n: i for i, n in enumerate(names)}
    rows = [unrealsdk.make_struct("BoneMirrorInfo", SourceIndex=index.get(other.get(n[:2], n[:2]) + n[2:], i), BoneFlipAxis=0)
            for i, n in enumerate(names)]
    mesh.SkelMirrorAxis = theirs.SkelMirrorAxis
    mesh.SkelMirrorFlipAxis = theirs.SkelMirrorFlipAxis
    mesh.SkelMirrorTable = rows  # stays: nothing else reads it


def _set_tree(comp: Any, template: Any) -> None:
    if comp is not None and template is not None and comp.AnimTreeTemplate != template:
        comp.SetAnimTreeTemplate(template)


def with_arms(pc: Any, hunter: str) -> bool:
    """The arms can do what that hunter's do, until restore_arms. Nothing to do for the character's own."""
    pawn = _pawn(pc)
    if pawn is None or pawn.Arms is None or hunter not in BODIES:
        return False
    core.always.pop(HOOK_ID, None)  # still waiting to give the last ones back
    if _lent[0]:
        _data_back(pawn)
    own = hunter_of(pawn)
    if not own or own == hunter:
        _tree_back(pawn)
        return False
    mine, theirs = pawn.BodyClass, _body(hunter)
    if theirs is None:
        return False
    arms = pawn.Arms
    m, t = mine.FirstPersonHands, theirs.FirstPersonHands
    _lent[0] = hunter
    _sockets(arms.SkeletalMesh, t.SkeletalMesh)
    # the later a set is in the list, the more it counts (Salvador's left hand reads the list the other way round:
    # with the "Unarmed" set in front it would find that one's Idle, Draw and Holster before the gun's)
    sets = [s for s in t.AnimSets if s not in list(m.AnimSets)]
    keep = list(m.AnimSets)
    if hunter == "salvador":
        keep = [s for s in keep if "Unarmed" not in s.Name]
        _swap(m, "AnimSets", [*[s for s in keep if s not in list(t.AnimSets)], *t.AnimSets])
        _mirror(arms, t.SkeletalMesh)
    elif sets:
        _swap(m, "AnimSets", [*sets, *keep])
    if hunter in ("salvador", "krieg"):
        _swap(mine, "DefaultFirstPersonWeaponHoldDef", theirs.DefaultFirstPersonWeaponHoldDef)
        _swap(mine, "FirstPersonWeaponHoldDefs", [*theirs.FirstPersonWeaponHoldDefs, *mine.FirstPersonWeaponHoldDefs])
        if "arms" not in _trees:
            _trees["arms"] = WeakPointer(arms.AnimTreeTemplate)
            arms.AnimTreeTemplate.ObjectFlags |= KEEP
        _set_tree(arms, t.AnimTreeTemplate)
    if hunter == "krieg":
        # the axe's swings and throws come from the third-person animation: the body needs them as well
        extra = [h for h in theirs.WeaponHoldDefs if str(h.HoldName) in ("Buzzaxe", "Badass")]
        _swap(mine, "WeaponHoldDefs", [*mine.WeaponHoldDefs, *extra])
        _swap(mine, "MeleeAkEvent", theirs.MeleeAkEvent)
    pawn.UpdateAnimSets()
    return True


def _data_back(pawn: Any) -> None:
    _take_back()
    _lent[0] = ""
    if pawn is not None and pawn.Arms is not None:
        pawn.UpdateAnimSets()


def _has_axe(pawn: Any) -> bool:
    return pawn.Weapon is not None and pawn.Weapon.Class.Name == "WillowBuzzaxeWeapon"


def _watch_axe() -> None:
    """A Rampage cut off by the next action skill leaves the axe in hand for good: a gun again if it doesn't go by itself."""
    due = time.monotonic() + AXE

    def check() -> None:
        if time.monotonic() < due:
            return
        core.always.pop(AXE_ID, None)
        me = _pawn(game.local_pc())
        if me is None or _lent[0] == "krieg" and _skill[0] is not None or not _has_axe(me):
            return
        other = me.OffHandWeapon
        for gun in map(me.InvManager.GetWeaponInSlot, (1, 2, 3, 4)):
            if gun is not None and gun != other:
                me.InvManager.SetCurrentWeapon(gun, False)
                return

    core.always[AXE_ID] = check


def _tree_back(pawn: Any) -> None:
    ptr = _trees.pop("arms", None)
    if ptr is not None and pawn is not None and pawn.Arms is not None:
        _set_tree(pawn.Arms, ptr())


def restore_arms(pc: Any, soon: bool = False) -> None:
    """The character's own arms again. soon: a moment later, when the axe or the left arm is out of the picture."""
    core.always.pop(HOOK_ID, None)
    if not _lent[0] and not _trees:
        return
    if not soon:
        pawn = _pawn(pc)
        if _lent[0]:
            _data_back(pawn)
        _tree_back(pawn)
        return
    due = time.monotonic() + BACK

    def wait() -> None:
        now = time.monotonic()
        if now < due:
            return
        me = _pawn(game.local_pc())
        if me is not None and now < due + 6:
            if _has_axe(me):
                return  # it's being put away
            # bReloading stays on after the axe until the next reload, so it says nothing there
            if _lent[0] != "krieg" and int(me.bReloading):
                return  # don't cut a reload short
        restore_arms(game.local_pc())

    core.always[HOOK_ID] = wait


# ---------------------------------------------------------------- following the game

def _mine(skill: Any, pawn: Any) -> Any:
    """The local player's controller if this is their action skill."""
    pc = game.local_pc()
    me = _pawn(pc)
    return pc if me is not None and pawn is not None and pawn._get_address() == me._get_address() else None


def _on_start(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    hunter = next((SKILL_CLASSES[c.Name] for c in obj.Class._superfields() if c.Name in SKILL_CLASSES), "")
    pc = _mine(obj, args.TheWillowPawn)
    if pc is None or not hunter:
        return
    _skill[0] = WeakPointer(obj)
    if hunter == "krieg":
        core.always.pop(AXE_ID, None)
    elif _has_axe(_pawn(pc)):
        _watch_axe()
    try:
        with_arms(pc, hunter)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] vault arms ({hunter}): {exc!r}")
        restore_arms(pc)


def _on_end(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """Told apart by the skill, not the pawn: that one can be gone already (and this very call clears it)."""
    mine = _skill[0]() if _skill[0] is not None else None
    if mine is not None and mine._get_address() == obj._get_address():
        _skill[0] = None
        restore_arms(game.local_pc(), soon=True)
        _watch_axe()


def _new_world() -> None:
    """The pawn is gone with the old map: only the shared data has to go back."""
    core.always.pop(HOOK_ID, None)
    core.always.pop(AXE_ID, None)
    _take_back()
    _lent[0] = ""
    _skill[0] = None
    _trees.clear()


def enable() -> None:
    if not has_hook(START, Type.PRE, HOOK_ID):
        add_hook(START, Type.PRE, HOOK_ID, _on_start)
        add_hook(END, Type.PRE, HOOK_ID, _on_end)
    core.world_changed[HOOK_ID] = _new_world
    for hunter in ("salvador", "krieg"):
        _body(hunter)  # loaded now, not when the skill starts


def disable() -> None:
    remove_hook(START, Type.PRE, HOOK_ID)
    remove_hook(END, Type.PRE, HOOK_ID)
    core.world_changed.pop(HOOK_ID, None)
    restore_arms(game.local_pc())
