"""
One skill tree per Vault Hunter on whatever class is being played: six branches of our own making, each with the ~15
skills of that hunter's best known builds (BUILDS), put into the player's live skill tree. Game thread only.

The class's own definitions are only changed for the moment the tree is built: the game itself (loading a save, a map
change) always builds the normal tree, and apply() goes on top.
"""

from __future__ import annotations

import time
from typing import Any, NamedTuple

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Block, Type, add_hook, remove_hook
from unrealsdk.unreal import WeakPointer

KEEP = 0x4000  # RF_Standalone: not garbage collected
POST_RENDER = "WillowGame.WillowGameViewportClient:PostRender"
PACKAGES = (
    "GD_Siren_Streaming_SF", "GD_Mercenary_Streaming_SF", "GD_Assassin_Streaming_SF",
    "GD_Soldier_Streaming_SF", "GD_Tulip_Mechro_Streaming_SF", "GD_Lilac_Psycho_Streaming_SF",
)


class Hunter(NamedTuple):
    key: str
    name: str
    title: str                  # the class name on the skill screen
    tree: str                   # SkillTreeDefinition, also the player class's SkillTreePath
    root: str                   # its action skill branch
    branches: tuple[str, ...]   # its own three branches, left to right (the normal game's)
    action: str                 # its action skill


def _h(key: str, name: str, title: str, tree: str, pkg: str, root: str, branches: tuple[str, ...], action: str) -> Hunter:
    return Hunter(key, name, title, tree, f"{pkg}.{root}", tuple(f"{pkg}.{b}" for b in branches), action)


HUNTERS: dict[str, Hunter] = {h.key: h for h in (
    _h("maya", "Maya", "Siren", "GD_Siren_Streaming.SkillTree.SkillTree_Siren",
       "GD_Siren_Skills.SkillTree", "Branch_ActionSkill_Phaselock",
       ("Branch_Motion", "Branch_Harmony", "Branch_Cataclysm"), "GD_Siren_Skills.Phaselock.Skill_Phaselock"),
    _h("salvador", "Salvador", "Gunzerker", "GD_Mercenary_Streaming.SkillTree.SkillTree_Mercenary",
       "GD_Mercenary_Skills.SkillTree", "Branch_ActionSkill_DualWield",
       ("Branch_GunLust", "Branch_Rampage", "Branch_Brawn"), "GD_Mercenary_Skills.ActionSkill.Skill_Gunzerking"),
    _h("zero", "Zer0", "Assassin", "GD_Assassin_Streaming.SkillTree.SkillTree_Assassin",
       "GD_Assassin_Skills.SkillTree", "Branch_ActionSkill_Deception",
       ("Branch_Sniping", "Branch_Cunning", "Branch_Bloodshed"), "GD_Assassin_Skills.ActionSkill.Skill_Deception"),
    _h("axton", "Axton", "Commando", "GD_Soldier_Streaming.SkillTree.SkillTree_Soldier",
       "GD_Soldier_Skills.SkillTree", "Branch_ActionSkill_Turret",
       ("Branch_Guerrilla", "Branch_Gunpowder", "Branch_Survival"), "GD_Soldier_Skills.Scorpio.Skill_Scorpio"),
    _h("gaige", "Gaige", "Mechromancer", "GD_Tulip_Mechro_Streaming.SkillTree.SkillTree_Mechromancer",
       "GD_Tulip_Mechromancer_Skills.SkillTrees", "Branch_ActionSkill_SummonDeathTrap",
       ("Branch_BestFriendsForever", "Branch_LittleBigTrouble", "Branch_EmbracingChaos"),
       "GD_Tulip_Mechromancer_Skills.Action.Skill_DeathTrap"),
    _h("krieg", "Krieg", "Psycho", "GD_Lilac_Psycho_Streaming.SkillTree.SkillTree_LilacPlayerClass",
       "GD_Lilac_SkillsBase.SkillTree", "Branch_ActionSkill_Pyromania",
       ("Branch_Bloodlust", "Branch_Mania", "Branch_Hellborn"), "GD_Lilac_SkillsBase.ActionSkill.Skill_Psycho"),
)}


def _find(cls: str, path: str) -> Any:
    try:
        return unrealsdk.find_object(cls, path)
    except ValueError:
        return None


def _branch(path: str) -> Any:
    return _find("SkillTreeBranchDefinition", path)


# ---------------------------------------------------------------- the hunters' packages

def _loaded(h: Hunter) -> bool:
    objs = (_find("SkillTreeDefinition", h.tree), _branch(h.root), _find("SkillDefinition", h.action),
            *(_branch(b) for b in h.branches))
    return all(o is not None and o.ObjectFlags & KEEP for o in objs)


def load_all() -> None:
    """Every hunter's skills in memory and safe from garbage collection. ~0.5 s the first time, then nothing."""
    if all(_loaded(h) for h in HUNTERS.values()):
        return
    for p in PACKAGES:
        unrealsdk.load_package(p)
    # Only the hunters' own trees and what's in them. Never everything of a class: an equipped relic makes a
    # SkillDefinition inside the map, and that one kept alive holds the old world: a fatal error on the next map change.
    for h in HUNTERS.values():
        for o in (_find("SkillTreeDefinition", h.tree), _branch(h.root), *(_branch(b) for b in h.branches)):
            if o is None:
                continue
            o.ObjectFlags |= KEEP
            if o.Class.Name != "SkillTreeBranchDefinition":
                continue
            if o.Layout is not None:
                o.Layout.ObjectFlags |= KEEP
            for tier in o.Tiers:
                for s in tier.Skills:
                    if s is not None:
                        s.ObjectFlags |= KEEP
    for o in unrealsdk.find_all("SkillDefinition", False):   # (an earlier version did pin those)
        if o.ObjectFlags & KEEP and any(w in o._path_name() for w in ("TheWorld", "Transient")):
            o.ObjectFlags &= ~KEEP
    missing = [h.name for h in HUNTERS.values() if not _loaded(h)]
    if missing:
        raise RuntimeError(f"skill trees not found: {', '.join(missing)}")


# ---------------------------------------------------------------- the builds
# Six tiers per hunter, three cells per tier ("-" = empty), without the hunter's package name.

BUILDS: dict[str, tuple[str, ...]] = {
    "maya": (
        "Motion.Ward Harmony.MindsEye Cataclysm.Flicker",
        "Motion.Accelerate Harmony.SweetRelease Cataclysm.Foresight",
        "Motion.Suspension Harmony.Wreck Cataclysm.CloudKill",
        "Motion.Converge - Cataclysm.ChainReaction",
        "Motion.Quicken Harmony.LifeTap Cataclysm.Reaper",
        "- Harmony.Scorn Cataclysm.Ruin",
    ),
    "salvador": (
        "Gun_Lust.LockedandLoaded Rampage.Inconceivable Brawn.Incite",
        "Gun_Lust.ImYourHuckleberry Rampage.AllInTheReflexes Rampage.LastLonger",
        "Gun_Lust.MoneyShot Gun_Lust.DivergentLikness -",
        "Gun_Lust.LayWaste Rampage.YippeeKiYay Rampage.DoubleYourFun",
        "Gun_Lust.KeepItPipingHot Rampage.GetSome Gun_Lust.DownNotOut",
        "Gun_Lust.NoKillLikeOverkill - Rampage.KeepFiring",
    ),
    "zero": (
        "Sniping.HeadShot Cunning.FastHands Bloodshed.KillingBlow",
        "Sniping.Killer Cunning.Ambush Bloodshed.Grim",
        "Sniping.Bore Cunning.RisingShot Bloodshed.Followthrough",
        "Cunning.Fearless Cunning.DeathMark Bloodshed.Execute",
        "- Cunning.Innervate -",
        "Sniping.CriticalAscention Cunning.DeathBlossom Bloodshed.ManyMustFall",
    ),
    "axton": (
        "Guerrilla.Ready Gunpowder.Impact Survival.Preparation",
        "Guerrilla.Sentry Gunpowder.MetalStorm Survival.Pressure",
        "Guerrilla.Willing Gunpowder.Battlefront Survival.QuickCharge",
        "Guerrilla.Onslaught Gunpowder.LongBowTurret Survival.Resourceful",
        "Guerrilla.ScorchedEarth Gunpowder.DoOrDie -",
        "Guerrilla.DoubleUp - Survival.Gemini",
    ),
    "gaige": (
        "BestFriendsForever.CloseEnough BestFriendsForever.CookingUpTrouble EmbraceChaos.Anarchy",
        "BestFriendsForever.TheBetterHalf LittleBigTrouble.Myelin EmbraceChaos.SmallerLighterFaster",
        "BestFriendsForever.UnstoppableForce EmbraceChaos.PreshrunkCyberpunk EmbraceChaos.Discord",
        "BestFriendsForever.UpshotRobot EmbraceChaos.TypecastIconoclast EmbraceChaos.RationalAnarchist",
        "BestFriendsForever.20PercentCooler BestFriendsForever.MadeOfSternerStuff EmbraceChaos.TheNthDegree",
        "BestFriendsForever.SharingIsCaring - -",
    ),
    "krieg": (
        "Bloodlust.BloodfilledGuns Mania.FeedTheMeat Hellborn.FuelTheFire",
        "Bloodlust.BloodBath Mania.EmbraceThePain Hellborn.NumbedNerves",
        "- Mania.ThrillOfTheKill Hellborn.DelusionalDamage",
        "Bloodlust.BoilingBlood Mania.StripTheFlesh Hellborn.ElementalElation",
        "Bloodlust.NervousBlood - Hellborn.ElementalEmpathy",
        "Bloodlust.Bloodsplosion Mania.ReleaseTheBeast Hellborn.RavingRetribution",
    ),
}
# --- end of BUILDS

PREFIX = {
    "maya": "GD_Siren_Skills.", "salvador": "GD_Mercenary_Skills.", "zero": "GD_Assassin_Skills.",
    "axton": "GD_Soldier_Skills.", "gaige": "GD_Tulip_Mechromancer_Skills.", "krieg": "GD_Lilac_Skills_",
}
# Krieg's skills count on these: no cell on the screen, switched on by the game itself when the tree is built
HELPERS = {"krieg": (
    "GD_Lilac_Skills_Bloodlust.Skills._Bloodlust",
    "GD_Lilac_Skills_Hellborn.Skills.FireStatusDetector",
    "GD_Lilac_Skills_Hellborn.Skills.AppliedStatusEffectListener",
)}
TIER_POINTS = 5


def cells(hunter: str) -> list[list[str | None]]:
    """The hunter's tree as shown: six rows of three skill paths (None = empty)."""
    out: list[list[str | None]] = []
    for row in BUILDS[hunter]:
        names = [None if n == "-" else PREFIX[hunter] + (n.replace(".", ".Skills.") if hunter == "krieg" else n) for n in row.split()]
        out.append((names + [None] * 3)[:3])
    return out


def skills(hunter: str) -> tuple[str, ...]:
    """That hunter's skills in the tree (paths), without the action skill and hidden helpers."""
    return tuple(p for row in cells(hunter) for p in row if p)


def hunter_of(pc: Any) -> Hunter | None:
    """The played character's own hunter."""
    path = pc.PlayerClass.SkillTreePath if pc is not None and pc.PlayerClass is not None else None
    return next((h for h in HUNTERS.values() if h.tree == path), None)


# ---------------------------------------------------------------- our branches

def _ours(key: str) -> str:
    return f"RandomVault_{key}"


def _make(cls: str, like: Any, name: str) -> Any:
    outer = like.Outer
    return _find(cls, f"{outer._path_name()}.{name}") or unrealsdk.construct_object(cls, outer, name, KEEP, like)


def _our_branch(h: Hunter) -> Any:
    """The hunter's branch with only BUILDS in it (made once, kept)."""
    like = _branch(h.branches[0])
    branch = _make("SkillTreeBranchDefinition", like, _ours(h.key))
    layout = _make("SkillTreeBranchLayoutDefinition", like.Layout, _ours(h.key) + "_Layout")
    layout.Tiers = like.Layout.Tiers
    branch.Tiers = like.Tiers
    branch.Children.clear()
    branch.Layout = layout
    branch.BranchName = h.name
    below = need = 0
    for i, row in enumerate(cells(h.key)):
        found = [_find("SkillDefinition", p) if p else None for p in row]
        layout.Tiers[i].bCellIsOccupied = [s is not None for s in found]
        tier = branch.Tiers[i]
        here = [s for s in found if s is not None]
        below += sum(s.MaxGrade for s in here)
        if i == 5:
            here += [_find("SkillDefinition", p) for p in HELPERS.get(h.key, ())]
        tier.Skills = here
        # five points open the next tier, less if this and the tiers above can't hold that many
        step = min(TIER_POINTS, below - need) if i < 5 else 1
        tier.PointsToUnlockNextTier = step
        need += step
    return branch


# ---------------------------------------------------------------- the live tree

def is_applied(pc: Any) -> bool:
    """The live tree is ours (six hunters)."""
    tree = pc.PlayerSkillTree if pc is not None else None
    if tree is None or len(tree.Branches) != 1 + len(HUNTERS):
        return False
    d = tree.Branches[1].Definition
    return d is not None and d.Name.startswith("RandomVault_")


def _rows(pc: Any) -> dict[str, tuple[Any, int]]:
    return {r.Definition._path_name(): (r.Definition, int(r.Grade)) for r in pc.PlayerSkillTree.Skills if r.Definition is not None}


def _borrowed(pc: Any) -> set[str]:
    """The other hunters' action skills: vault/actions.py gives them rows (and a grade, for the HUD), nobody paid for them."""
    own = hunter_of(pc)
    return {h.action for h in HUNTERS.values() if h != own}


def grades(pc: Any) -> dict[str, int]:
    """Invested skills: {skill path: grade}, the character's own action skill included, borrowed ones not."""
    if pc is None or pc.PlayerSkillTree is None:
        return {}
    skip = _borrowed(pc)
    return {p: g for p, (_, g) in _rows(pc).items() if g > 0 and p not in skip}


def set_grades(pc: Any, wanted: dict[str, int]) -> None:
    """
    Exactly these grades: every other skill of the tree goes to 0. In our tree the action skill keeps its point unless
    wanted says 0 (everything is locked without it).
    Free: skill points are left alone. Skills not in the tree are skipped.
    """
    h = hunter_of(pc)
    if h is None or pc.PlayerSkillTree is None:
        return
    keep = h.action if is_applied(pc) else None
    skip = _borrowed(pc)
    todo = []
    for path, (skill, have) in _rows(pc).items():
        if path in skip:
            continue
        grade = max(0, min(int(wanted.get(path, have if path == keep else 0)), skill.MaxGrade))
        if grade != have:
            todo.append((skill, have, grade))
    if any(have > 0 and grade == 0 for _, have, grade in todo):
        # a skill can't be switched off by itself safely (see _start): start over with what stays
        after = grades(pc)
        after.update({skill._path_name(): grade for skill, _, grade in todo})
        _rebuild(pc, h, [b.Definition for b in pc.PlayerSkillTree.Branches][1:], after)
        return
    for skill, _, grade in todo:
        pc.PlayerSkillTree.SetSkillGrade(skill, grade)
        pc.GetSkillManager().UpdateSkillGrade(pc, skill, grade)
    if todo:
        _wake_soon(pc)


# Switching skills off (DeactivateAllSkillTreeSkillsForPlayer) only finishes on the game's next tick, and takes what was
# started since with it. So after a change the invested skills are started a moment later, by a hook of our own: it still
# runs when the mod is turned off right after, and a map change doesn't lose it.
WAKE_S = 0.4       # game time, after the last change
WAKE_AGAIN_S = 1.0   # a second look
WAKE = "random_vault_wake"
STARTED_BY_US = (0, 4)   # skill types CheckSkillActivation starts: passive, proficiency (kill skills etc. wait for a trigger)

_waking: dict[str, Any] = {}


def _health(pc: Any) -> float:
    """How full the health bar is. No character yet (loading in): full, as the game spawns you."""
    pawn = pc.Pawn
    top = float(pawn.GetMaxHealth()) if pawn is not None else 0.0
    return min(1.0, float(pawn.GetHealth()) / top) if top > 0 else 1.0


def _refill(pc: Any, part: float) -> None:
    """While the skills were off, max health was lower and cut the health down: back to the same part of the bar."""
    pawn = pc.Pawn
    if pawn is None or pawn.Class.Name != "WillowPlayerPawn" or part <= 0 or pawn.GetHealth() <= 0 or pawn.IsInjured():
        return
    want = part * float(pawn.GetMaxHealth())
    if pawn.GetHealth() < want:
        pawn.SetHealth(want)


def _wake_soon(pc: Any) -> None:
    if "health" not in _waking:   # several changes in a row: how it was before the first
        _waking["health"] = _health(pc)
    _waking.update(pc=WeakPointer(pc), due=pc.WorldInfo.TimeSeconds + WAKE_S, left=2, tries=20, since=time.monotonic())
    remove_hook(POST_RENDER, Type.POST, WAKE)
    add_hook(POST_RENDER, Type.POST, WAKE, _on_wake_frame)


def _on_wake_frame(*_: Any) -> None:
    try:
        pc = _waking["pc"]()
        if pc is None or pc.WorldInfo is None or pc.PlayerSkillTree is None:   # gone, or loading
            done = pc is None or time.monotonic() - _waking["since"] > 60
        else:
            now = pc.WorldInfo.TimeSeconds   # stands still while the game is paused, like the switching off does
            if _waking["due"] - 2 < now < _waking["due"]:
                return
            _waking["left"] -= wake(pc)
            _waking["tries"] -= 1
            _waking["due"] = now + WAKE_AGAIN_S
            done = _waking["left"] <= 0 or _waking["tries"] <= 0
            if done:
                _refill(pc, _waking["health"])
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] vault skills not started: {exc!r}")
        done = True
    if done:
        _waking.pop("health", None)
        remove_hook(POST_RENDER, Type.POST, WAKE)


def wake(pc: Any) -> bool:
    """
    Starts every invested passive that isn't running, the way the game does. False: some are still being switched off.
    Never call SkillEffectManager.ActivateSkill / DeactivateSkill from Python: a skill that (de)activates another one
    re-enters the function while the SDK has it marked native, and the game hangs for good.
    """
    want = {p: s for p, (s, g) in _rows(pc).items() if g > 0 and int(s.SkillType) in STARTED_BY_US}
    running, ending = set(), set()
    for a in pc.GetSkillManager().ActiveSkills:
        path = a.Definition._path_name() if a.Definition is not None and a.SkillInstigator == pc else None
        if path in want:
            (running if int(a.SkillState) and not a.bWantsToDeactivate else ending).add(path)
    for path, skill in want.items():
        if path not in running and path not in ending:
            pc.CheckSkillActivation(skill)
    return not ending


def _rebuild(pc: Any, h: Hunter, branches: list[Any], wanted: dict[str, int]) -> None:
    """The live tree made new from these branches with these grades. The class's own definition is put back."""
    tree = pc.PlayerSkillTree
    root = _branch(h.root)
    _close_screen(pc)
    # what's in the old tree has to be switched off while it's still in there, or it keeps running next to the new one
    pc.GetSkillManager().DeactivateAllSkillTreeSkillsForPlayer(pc)
    try:
        root.Children = branches
        # Initialize appends: without this every branch would be in there twice. It also starts Krieg's helpers.
        tree.Branches.clear()
        tree.Tiers.clear()
        tree.Skills.clear()
        tree.bInitialized = False
        tree.Initialize(_find("SkillTreeDefinition", h.tree))
    finally:
        root.Children = [_branch(b) for b in h.branches]
    for path, (skill, _) in _rows(pc).items():
        if wanted.get(path, 0) > 0:
            tree.SetSkillGrade(skill, min(wanted[path], skill.MaxGrade))
    _wake_soon(pc)


def apply(pc: Any) -> bool:
    """
    Six branches, one per hunter, in the player's tree. Skills that are in both trees keep their grade, and the action
    skill has its point from level 5 on (the branches are locked without it). Safe to call again.
    """
    h = hunter_of(pc)
    if h is None or pc.PlayerSkillTree is None:
        return False
    load_all()
    if not is_applied(pc):
        _rebuild(pc, h, [_our_branch(o) for o in HUNTERS.values()], grades(pc))
    open_branches(pc)
    enable()
    return True


def open_branches(pc: Any) -> None:
    """The action skill's point, from level 5 on."""
    h = hunter_of(pc)
    if h is not None and pc.PlayerReplicationInfo.ExpLevel >= 5 and not grades(pc).get(h.action):
        pc.PlayerSkillTree.SetSkillGrade(_find("SkillDefinition", h.action), 1)


def restore(pc: Any) -> None:
    """The class's own three branches again (with the grades of skills that are in both)."""
    disable()
    h = hunter_of(pc)
    if h is not None and is_applied(pc):
        _rebuild(pc, h, [_branch(b) for b in h.branches], grades(pc))


# ---------------------------------------------------------------- the skill screen
# The game's screen has three tree clips (Tree1-3), one in front of the others. Three copies make six; the game's own code
# fills and runs them once its NumBranchesPerTree says 6. What moves them only knows three, so that part is ours:
# a page per hunter, looking like the game's own screen, and its overview with all six and the character out of the way.

SKILLS = "_level0.skills"
SCREEN = "WillowGame.SkillTreeGFxObject:"
HOOK = "random_vault_tree"
COLORS = (("green", "green"), ("blue", "blue"), ("orange", "red"))   # frames of the border and the fill
LEFT, PITCH, TOP, SCALE = -405.0, 165.0, -142.0, 60.0   # the overview
FRONT, ASIDE, BEHIND, ASIDE_ALPHA = (15.0, 17.0), 330.0, -5500.0, 85.0   # a page: the game's own numbers
UNDER_INFO = 3   # rows of the tree on the left that are under the description
SLIDE_S = 0.3
SETTLE_S = 0.6   # the screen's own opening animations (0.35 s) end by then
PAGE_KEYS = {"A": -1, "D": 1, "MouseScrollUp": -1, "MouseScrollDown": 1, "XboxTypeS_LeftTrigger": -1, "XboxTypeS_RightTrigger": 1}

_kinds: list[Any] = []
_settle: list[Any] = [0.0, None, 0]   # until when to keep placing things, the screen (WeakPointer), frames so far
_page = [0]           # the hunter in front
_last: list[int | None] = [None]   # the page that was open when the screen closed
_over = [False]       # the overview is showing
_depths: list[int] = []   # the three original trees' depths, front one last
_bought = [False]     # a skill was clicked in the overview: back to that one's page
_at: dict[int, tuple[float, ...]] = {}     # where each tree is now: x, y, z, scale, alpha
_slide: list[Any] = [0.0, {}]   # when the slide started, where the trees were then


def _val(v: Any) -> Any:
    if not _kinds:
        e = unrealsdk.find_enum("ASType")
        _kinds.extend((e.AS_Number, e.AS_String))
    if isinstance(v, str):
        return unrealsdk.make_struct("ASValue", Type=_kinds[1], S=v)
    return unrealsdk.make_struct("ASValue", Type=_kinds[0], N=float(v))


def _call(movie: Any, path: str, *args: Any) -> None:
    movie.Invoke(f"{SKILLS}.{path}", [_val(a) for a in args])


def _put(movie: Any, clip: str, **values: float) -> None:
    for k, v in values.items():
        movie.SetVariableNumber(f"{SKILLS}.{clip}._{k}", float(v))


def _ours_open(screen: Any) -> Any:
    """The screen's movie, if it shows our tree."""
    movie = screen.Movie
    pc = screen.WPCOwner
    return movie if movie is not None and pc is not None and is_applied(pc) else None


def _close_screen(pc: Any) -> None:
    """An open skill screen still belongs to the old tree: its cells do nothing any more. Opened again it's right."""
    movie = pc.GFxUIManager.GetPlayingMovie() if pc.GFxUIManager is not None else None
    if movie is None or movie.Class.Name != "StatusMenuExGFxMovie" or int(movie.CurrentScreen) != 4 or movie.bClosing:
        return
    movie.bShouldSaveGame = False   # not in the middle of a change: it could put this build into the real save
    movie.Hide()


def _show(movie: Any, clip: str, on: bool) -> None:
    movie.SetVariableBool(f"{SKILLS}.{clip}._visible", on)


def _spots() -> dict[int, tuple[float, ...]]:
    """Where every tree belongs: x, y, z, scale, alpha."""
    n = range(len(HUNTERS))
    if _over[0]:
        return {i: (LEFT + PITCH * i, TOP, 0.0, SCALE, 100.0) for i in n}
    # further away than one page: not shown, waiting where it slides in from
    return {i: (FRONT[0] + ASIDE * max(-2, min(2, i - _page[0])), FRONT[1], BEHIND * min(2, abs(i - _page[0])), 100.0,
                (100.0, ASIDE_ALPHA, 0.0)[min(2, abs(i - _page[0]))]) for i in n}


def _place(screen: Any) -> None:
    """The trees where they belong, or on their way there."""
    movie = _ours_open(screen)
    if movie is None:
        return
    part = min(1.0, max(0.0, (time.monotonic() - _slide[0]) / SLIDE_S))
    part = 1.0 - (1.0 - part) ** 2
    for i, to in _spots().items():
        was = _slide[1].get(i, to)
        x, y, z, scale, alpha = at = tuple(f + (t - f) * part for f, t in zip(was, to))
        if part < 1.0 and at == was == to and _at.get(i) == at:
            continue
        _at[i] = at
        _put(movie, f"Tree{i + 1}", x=x, y=y, z=z, xscale=scale, yscale=scale, alpha=alpha)
        if part >= 1.0:
            _show(movie, f"Tree{i + 1}", alpha > 0)
    if _over[0]:   # below the trees: the class and points, the action skill and the description
        _put(movie, "InformationBox", x=-330, y=-42)
        _put(movie, "InformationBox.infoWrapper", x=235, y=56, xscale=74, yscale=74)
        _put(movie, "ActiveAbility", x=-330, y=70)
    else:
        _put(movie, "InformationBox", x=-298.7, y=-28)
        _put(movie, "InformationBox.infoWrapper", x=-114.2, y=-164.5, xscale=100, yscale=100)
        _put(movie, "ActiveAbility", x=15.9, y=-238.5)
    for clip in ("InformationBox", "ActiveAbility"):
        _put(movie, clip, z=0, xscale=100, yscale=100, alpha=100)


def _arrange(screen: Any, movie: Any) -> None:
    """What a page or the overview shows besides where the trees are: order, arrows, cells under the description, character."""
    page, over = _page[0], _over[0]
    for i in range(len(HUNTERS)):
        if over or abs(i - page) <= 1:
            _show(movie, f"Tree{i + 1}", True)
        _show_cells(movie, i, 0 if over or i != page - 1 else UNDER_INFO)
    if len(_depths) == 3 and not over:   # in front of its neighbours, and all of them behind the description
        for i, depth in ((page, _depths[2]), (page - 1, _depths[1]), (page + 1, _depths[0])):
            if 0 <= i < len(HUNTERS):
                _call(movie, f"Tree{i + 1}.swapDepths", depth)
    _show(movie, "arrowLeft", not over and page > 0)
    _show(movie, "arrowRight", not over and page < len(HUNTERS) - 1)
    _character(screen.WPCOwner, not over)


def _show_cells(movie: Any, i: int, hidden_rows: int) -> None:
    for t, row in enumerate(cells(list(HUNTERS)[i])):
        for c, path in enumerate(row):
            for part in ("Cell", "Highlight", "Rollover"):
                _show(movie, f"Tree{i + 1}.SkillRow{t + 1}.{part}{c + 1}", path is not None and t >= hidden_rows)


def _character(pc: Any, shown: bool) -> None:
    """
    The character standing next to the menu. The game takes it away itself when the menu closes, and while the camera has
    no room (a wall behind you), where it would fill the screen.
    """
    pawn = pc.Pawn if pc is not None else None
    if pawn is not None and pawn.Class.Name == "WillowPlayerPawn" and pawn.bViewingThirdPersonMenu:
        pawn.SetMenuMeshVisibility(shown and not pawn.bLastMenuMeshHidden, False)


def _move(screen: Any) -> None:
    """The page the game wants to show now, or its overview."""
    movie = _ours_open(screen)
    if movie is None:
        return
    over = bool(screen.bOverviewMode)
    page = _page[0]
    if not over:
        if _over[0] and not _bought[0]:   # back from the overview: the page from before it
            screen.OverrideBranchNum = page
        page = max(0, min(len(HUNTERS) - 1, int(screen.GetEffectiveCurrentBranchNumber())))
        screen.BranchNavPref = page   # down from the action skill goes into the tree in front
    if over != _over[0]:
        _bought[0] = False
    elif page == _page[0]:
        return
    if not over and page != _page[0]:
        movie.PlayUISound("SkillsTreeSlide")
    _slide[:] = [time.monotonic(), dict(_at)]
    _page[0], _over[0] = page, over
    _arrange(screen, movie)
    _hold(screen, SLIDE_S + 0.1)


def _hold(screen: Any, secs: float) -> None:
    """Keep placing things every frame for this long."""
    _settle[0] = max(_settle[0], time.monotonic() + secs)
    _settle[1] = WeakPointer(screen)
    remove_hook(POST_RENDER, Type.POST, HOOK)
    add_hook(POST_RENDER, Type.POST, HOOK, _on_render)


def _progress(screen: Any) -> None:
    """How far each copied tree is filled in (the game does its own three)."""
    movie = _ours_open(screen)
    if movie is None:
        return
    spent = grades(screen.WPCOwner)
    for i, key in enumerate(HUNTERS):
        if i >= 3:
            points = sum(spent.get(p, 0) for p in skills(key))
            _call(movie, f"Tree{i + 1}.ProgressBackground.gotoAndStop", max(1, min(999, points * 1000 // 26)))


def _add_trees(movie: Any) -> None:
    """Three more tree clips, and the frames of all six flat (set back as far as the game has them, they'd slide aside)."""
    _depths[:] = sorted(int(movie.Invoke(f"{SKILLS}.Tree{i}.getDepth", []).N) for i in (1, 2, 3))
    for i in range(len(HUNTERS)):
        clip = f"Tree{i + 1}"
        if i >= 3:
            border, back = COLORS[i % 3]
            _call(movie, "Tree1.duplicateMovieClip", clip, 200 + i)
            _call(movie, clip + ".BorderColor.gotoAndStop", border)
            movie.SetVariableString(f"{SKILLS}.{clip}.BorderColor.ActionName", f"selecttree{i + 1}")
            _call(movie, clip + ".ProgressBackground.gotoAndStop", 1)
            _call(movie, clip + ".ProgressBackground.BackgroundColor.gotoAndStop", back)
            movie.SetVariableNumber(f"{SKILLS}.{clip}.TreeName.textColor",
                                    movie.GetVariableNumber(f"{SKILLS}.Tree{i % 3 + 1}.TreeName.textColor"))
        _put(movie, clip + ".BorderColor", x=-99, z=0, xscale=100, yscale=100)
        _put(movie, clip + ".ProgressBackground", x=-99, z=0, xscale=100, yscale=100)


def _fill_trees(screen: Any, movie: Any) -> None:
    """The copies' cells, a frame after they were made (before that they don't take icons), then names and gaps."""
    tree = screen.WPCOwner.PlayerSkillTree
    for i in range(3, len(HUNTERS)):
        tree.InitializeGFxHelper(screen, i)
        screen.UpdateAllSkillIcons_Branch(i)
    screen.UpdateAllSkillIcons()   # the action skill's too: the game does it while moving the trees, which we don't let it
    for i, h in enumerate(HUNTERS.values()):   # (filling a copy writes its name on the third tree)
        movie.SetVariableString(f"{SKILLS}.Tree{i + 1}.TreeName.text", h.name)
    _arrange(screen, movie)
    _progress(screen)


def _on_open(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    ours = args.WPC is not None and is_applied(args.WPC)
    args.SkillDef.NumBranchesPerTree = len(HUNTERS) if ours else 3
    if ours and args.WPC.SavedSkillTreeSkill is None:   # the first time: the character's own tree in front
        args.WPC.SavedBranchNavPref = list(HUNTERS.values()).index(hunter_of(args.WPC))


def _on_tree(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    movie = _ours_open(obj) if args.TreeNum == 2 else None
    if movie is None:
        return
    _over[0] = _bought[0] = False
    pc = obj.WPCOwner
    if _last[0] is not None:   # the page from the last time
        obj.OverrideBranchNum = obj.BranchNavPref = _last[0]
    elif pc.SavedSkillTreeSkill is None:   # (the game starts with its middle one)
        obj.BranchNavPref = pc.SavedBranchNavPref
    _page[0] = max(0, min(len(HUNTERS) - 1, int(obj.GetEffectiveCurrentBranchNumber())))
    _at.clear()
    _slide[:] = [0.0, {}]
    _add_trees(movie)
    _place(obj)
    _settle[:] = [0.0, None, 0]
    _hold(obj, SETTLE_S)


def _on_close(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """Another tab, or the menu closing: the character back."""
    if _ours_open(obj) is not None:
        _last[0] = _page[0]
    if _over[0]:
        _over[0] = False
        _character(obj.WPCOwner, True)


def _on_render(*_: Any) -> None:
    """Only for the moment the screen opens: fills the copies, and holds everything until the opening animations end."""
    screen = _settle[1]() if _settle[1] is not None else None
    movie = _ours_open(screen) if screen is not None else None
    if movie is None or time.monotonic() > _settle[0]:
        remove_hook(POST_RENDER, Type.POST, HOOK)
        _settle[1] = None
    if movie is None:
        return
    _settle[2] += 1
    if _settle[2] == 3:
        _fill_trees(screen, movie)
    _place(screen)


def _on_move(obj: Any, _args: Any, _ret: Any, _func: Any) -> Any:
    """The game bringing the selected tree to the front, or its overview. It only knows three trees: ours instead."""
    if _ours_open(obj) is None:
        return None
    _move(obj)
    return Block


def _on_depths(obj: Any, _args: Any, _ret: Any, _func: Any) -> Any:
    return Block if _ours_open(obj) is not None else None


def _on_click(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    """
    As the game has it: a click in the tree in front buys, a click in one behind it brings that one to the front.
    In the overview nothing moves, so there a click always buys.
    """
    if _ours_open(obj) is None or args.CellSkill is None:
        return
    path = args.CellSkill._path_name()
    for i, key in enumerate(HUNTERS):
        if path in skills(key):
            obj.HACK_PrevBranchForClick = i if _over[0] else _page[0]
            if _over[0]:
                _bought[0] = True
            elif i != _page[0]:
                obj.OverrideBranchNum = i


def _on_clicked(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    if _ours_open(obj) is not None and not _over[0]:
        _move(obj)


def _turn(screen: Any, page: int) -> None:
    if not _over[0] and 0 <= page < len(HUNTERS):
        screen.OverrideBranchNum = page
        _move(screen)


def _on_button(obj: Any, args: Any, _ret: Any, _func: Any) -> Any:
    """A click on the frame of one of the copied trees (the game knows the other three)."""
    name = str(args.ActionName).lower()
    if name not in ("selecttree4", "selecttree5", "selecttree6") or obj.SkillTreePanel is None or _ours_open(obj.SkillTreePanel) is None:
        return None
    _turn(obj.SkillTreePanel, int(name[-1]) - 1)
    return Block


def _on_key(obj: Any, args: Any, _ret: Any, _func: Any) -> Any:
    """A / D, the mouse wheel and the triggers turn the page too."""
    step = PAGE_KEYS.get(str(args.ukey))
    screen = obj.SkillTreePanel
    if step is None or screen is None or _ours_open(screen) is None:
        return None
    if int(args.uevent) == 0:   # pressed
        _turn(screen, _page[0] + step)
    return Block, True


def _on_reset(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """All points refunded: the action skill keeps its one, or every branch would be locked."""
    if is_applied(obj):
        from . import state

        open_branches(obj)
        state.refresh_points(obj)


def _on_progress(_obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    if args.GFxHelper is not None:
        _progress(args.GFxHelper)


_HOOKS = (
    (SCREEN + "HandleOpen", Type.PRE, _on_open),
    (SCREEN + "extInitTree", Type.POST, _on_tree),
    (SCREEN + "OnCellClicked", Type.PRE, _on_click),
    (SCREEN + "OnCellClicked", Type.POST, _on_clicked),
    (SCREEN + "UpdateBranchLocations", Type.PRE, _on_move),
    (SCREEN + "UpdateBranchDepths", Type.PRE, _on_depths),
    (SCREEN + "HandleClose", Type.PRE, _on_close),
    ("WillowGame.StatusMenuExGFxMovie:extGenericButtonClicked", Type.PRE, _on_button),
    ("WillowGame.StatusMenuExGFxMovie:HandleSkillsInputKey", Type.PRE, _on_key),
    ("WillowGame.WillowPlayerController:ServerPurchaseSkillTreeReset", Type.POST, _on_reset),   # HandleSkillTreeReset never gets to hooks
    ("WillowGame.PlayerSkillTree:UpdateBranchProgression", Type.POST, _on_progress),
)


def enable() -> None:
    """The skill screen's hooks on."""
    for func, kind, cb in _HOOKS:
        remove_hook(func, kind, HOOK)
        add_hook(func, kind, HOOK, cb)


def disable() -> None:
    """The skill screen's hooks off."""
    for func, kind, _ in _HOOKS:
        remove_hook(func, kind, HOOK)
    remove_hook(POST_RENDER, Type.POST, HOOK)
    d = _find("SkillTreeGFxDefinition", "UI_SkillTree.Definitions.Gfx_SkillTree")
    if d is not None:
        d.NumBranchesPerTree = 3
