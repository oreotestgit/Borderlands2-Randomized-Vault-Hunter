"""
Skills that only work with their own hunter's action skill, made to work with whichever action skill runs.

Data changes (CONSTRAINTS, FLAGS) are put in by enable() and taken back exactly by disable(). The rest happens when an
action skill starts or ends and when an enemy dies: nothing runs per frame.

Action skill augments (ESkillType 2) need nothing from here: the game's ActionSkillCallback runs all invested ones with
any action skill.

Never call SkillEffectManager.ActivateSkill / DeactivateSkill from Python: while Python calls a function the SDK flags
it native, and a skill that (de)activates another one runs the same function again inside: BL2 hangs for good.
"""

from __future__ import annotations

from typing import Any

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Type, add_hook, remove_hook

from . import engine as game
from . import engine as c

KEEP = 0x4000  # RF_Standalone: not garbage collected
EQUAL, GREATER = 0, 4  # EComparisonOperator

PHASELOCK = "GD_Siren_Skills.Phaselock.Skill_Phaselock"
GUNZERK = "GD_Mercenary_Skills.ActionSkill.Skill_Gunzerking"
DECEPTION = "GD_Assassin_Skills.ActionSkill.Skill_Deception"
DEATHTRAP = "GD_Tulip_Mechromancer_Skills.Action.Skill_DeathTrap"
TURRET = "GD_Soldier_Skills.Scorpio.Skill_Scorpio"
BUZZAXE = "GD_Lilac_SkillsBase.ActionSkill.Skill_Psycho"
ACTIONS = (PHASELOCK, GUNZERK, DECEPTION, DEATHTRAP, TURRET, BUZZAXE)

RUIN = "GD_Siren_Skills.Cataclysm.Ruin"
CONVERGE = "GD_Siren_Skills.Motion.Converge"
SUSPENSION = "GD_Siren_Skills.Motion.Suspension"
SWEETRELEASE = "GD_Siren_Skills.Harmony.SweetRelease"
LASTLONGER = "GD_Mercenary_Skills.Rampage.LastLonger"
YIPPEE = "GD_Mercenary_Skills.Rampage.YippeeKiYay"
MANYMUSTFALL = "GD_Assassin_Skills.Bloodshed.ManyMustFall"
UPSHOT = "GD_Tulip_Mechromancer_Skills.BestFriendsForever.UpshotRobot"

# ---------------------------------------------------------------- what is changed in the game's data

# "while an enemy is Phaselocked / the turret is out / Buzz Axe Rampage runs" -> "while any action skill runs".
# Not Release the Beast: it also wants a flag only Krieg's own class sets (Buzz Axe started below a third of health).
# (skill, which of its constraints, class and name of the condition the game ships with)
CONSTRAINTS = (
    ("GD_Siren_Skills.Harmony.Wreck", 0, "AttributeExpressionEvaluator", "AttributeExpressionEvaluator_20"),
    ("GD_Siren_Skills.Cataclysm.ChainReaction", 0, "AttributeExpressionEvaluator", "AttributeExpressionEvaluator_20"),
    ("GD_Soldier_Skills.Gunpowder.Battlefront", 0, "AttributeExpressionEvaluator", "AttributeExpressionEvaluator_25"),
    ("GD_Lilac_Skills_Bloodlust.Skills.TasteOfBlood", 0, "SkillExpressionEvaluator", "SkillExpressionEvaluator_0"),
)
# conditions that compare a number: (skill, class, condition, (operator, number) ours, the game's)
# Keep It Piping Hot wants a cooldown rate of exactly 1, so any cooldown skill (Quicken, Resourceful...) turns it off
NUMBERS = (
    ("GD_Mercenary_Skills.Gun_Lust.KeepItPipingHot", "AttributeExpressionEvaluator", "AttributeExpressionEvaluator_21",
     (GREATER, 0.0), (EQUAL, 1.0)),
)
# (class, object, property, ours, the game's)
FLAGS = (
    # The Nth Degree restarts its ricochet skill on every Nth hit; stacked copies froze the game with a boosted grade
    ("Behavior_ActivateSkill", "GD_Tulip_Mechromancer_Skills.EmbraceChaos.TheNthDegree:BehaviorProviderDefinition_0."
     "Behavior_ActivateSkill_12", "bNoSkillStacking", True, False),
)
ANY = "RandomVault_AnyActionSkill"  # our condition, kept inside Wreck

# ---------------------------------------------------------------- what our code does on events

# skill -> (the action skill it's built into, share of the running skill's duration it adds per grade)
LONGER = {SUSPENSION: (PHASELOCK, 0.10), LASTLONGER: (GUNZERK, 0.15)}
# skill -> (the action skill it's built into, seconds per grade a kill adds, only melee kills)
KILL_TIME = {YIPPEE: (GUNZERK, 0.6, False), UPSHOT: (DEATHTRAP, 1.0, False), MANYMUSTFALL: (DECEPTION, 2.0, True)}
# RUIN and CONVERGE: strike the enemy you're looking at and those around it when another action skill starts
# SWEETRELEASE: every kill while another action skill runs heals
ORB_HEAL = 0.03  # of max health, per grade and kill; twice that below half health

RANGE = 3500.0  # how far away the enemy in front may be
RADIUS = 800.0
PULL, LIFT = 1.7, 260.0  # Converge: speed towards the middle per unit of distance, speed upwards
MAX_HIT = 8  # enemies per strike
MAX_EXTRA = 20.0  # seconds kills can add to one use

# the action skill in use: its path, the seconds kills added
_run: dict[str, Any] = {"skill": "", "extra": 0.0}
_on = [False]


def _find(cls: str, path: str) -> Any:
    try:
        return unrealsdk.find_object(cls, path)
    except ValueError:
        return None


def _skill(path: str) -> Any:
    return _find("SkillDefinition", path)


# ---------------------------------------------------------------- data in / out

def _make(cls: str, name: str) -> tuple[Any, bool]:
    """Our object of that name inside the first changed skill, and whether it's new."""
    path = CONSTRAINTS[0][0]
    obj = _find(cls, f"{path}:{name}")
    return (obj, False) if obj is not None else (unrealsdk.construct_object(cls, _skill(path), name, KEEP), True)


def _any_running() -> Any:
    """
    "One of the six action skills runs": five ors, each with one more skill. (The game's own ActionSkillState condition
    doesn't count Deathtrap and the turret.)
    """
    whole = None
    for i, action in enumerate(ACTIONS):
        one, _ = _make("SkillExpressionEvaluator", f"{ANY}_{i}")
        one.Skill = _skill(action)
        if whole is None:
            whole = one
            continue
        both, new = _make("CompoundExpressionEvaluator", f"{ANY}_or{i}")
        if new:
            both.Operator = type(both.Operator)["CEOP_Or"]
            both.Expression1, both.Expression2 = whole, one
        whole = both
    return whole


def _data(ours: bool) -> None:
    for path, i, cls, name in CONSTRAINTS:
        s = _skill(path)
        if s is None:
            continue
        ev = _any_running() if ours else _find(cls, f"{path}:{name}")
        if ev is None:
            logging.error(f"[Randomized Vault Hunter] links: {path} condition not found")
            continue
        now = s.SkillConstraints[i].Evaluator
        if now is not None and "TheWorld" not in now._path_name():
            now.ObjectFlags |= KEEP  # out of its skill nothing else holds the game's own one: gone at the next map change
        if now != ev:
            s.SkillConstraints[i].Evaluator = ev
    for path, cls, name, mine, theirs in NUMBERS:
        ev = _find(cls, f"{path}:{name}")
        if ev is not None:
            ev.Expression.ComparisonOperator, ev.Expression.ConstantOperand2 = mine if ours else theirs
    for cls, path, prop, mine, theirs in FLAGS:
        o = _find(cls, path)
        if o is not None:
            setattr(o, prop, mine if ours else theirs)


# ---------------------------------------------------------------- helpers

def _grade(pc: Any, path: str) -> int:
    s = _skill(path)
    return int(pc.GetSkillGrade(s)) if s is not None else 0


def _add_time(pc: Any, secs: float) -> None:
    """The running action skill lasts this much longer."""
    s = _skill(_run["skill"])
    active = pc.GetSkillManager().GetActiveSkillForInstigatorByDefinition(pc, s) if s is not None else None
    if active is not None:
        active.StartTime += secs


def _target() -> Any:
    """The enemy closest to the middle of the view (in a wide cone), or None."""
    me = game.pawn()
    if me is None:
        return None
    here, look = c.loc(me), c.player_forward()
    best, score = None, -1.0
    for e in c.enemies(RANGE):
        at = c.loc(e)
        d = max(1.0, c.dist(here, at))
        cos = ((at[0] - here[0]) * look[0] + (at[1] - here[1]) * look[1]) / d
        rank = cos - 0.5 * d / RANGE
        if cos > 0.5 and rank > score:
            best, score = e, rank
    return best


# ---------------------------------------------------------------- the strike

def _strike(pc: Any, enemy: Any) -> None:
    """What Phaselock does to the enemies with Ruin and Converge, on this one and those around it."""
    from .engine import SLAG, apply_status, damage

    ruin, pull = _grade(pc, RUIN), _grade(pc, CONVERGE)
    at = c.loc(enemy)
    near = sorted(((c.dist(c.loc(e), at), e) for e in c.enemies(RANGE + RADIUS)), key=lambda p: p[0])
    base = c.enemy_health_at(c.player_level())
    if ruin:
        c.emitter("FX_CHAR_Siren.Particles.Part_Ruin", at)
    if pull:
        c.emitter("FX_CHAR_Siren.Particles.Part_Converge", at)
    for d, e in [p for p in near if p[0] < RADIUS][:MAX_HIT]:
        if ruin:
            apply_status(e, SLAG)
            damage(e, base * 0.25)
            apply_status(e, "GD_Corrosive.StatusEffect.Status_Corrosive", dps=base * 0.05)
        if pull and d > 120 and not c.bosslike(e):
            # the way an explosion throws them (it holds the AI until they land): a speed set by hand is gone a frame later
            p = c.loc(e)
            e.HandleMomentum(c.vec((at[0] - p[0]) * PULL, (at[1] - p[1]) * PULL, LIFT), c.vec(*p), None)


# ---------------------------------------------------------------- an action skill starts / ends, an enemy dies

def _started(skill: str) -> None:
    pc = game.pc()
    if pc is None or pc.PlayerSkillTree is None:
        return
    _run.update(skill=skill, extra=0.0)
    longer = sum(share * _grade(pc, path) for path, (own, share) in LONGER.items() if own != skill)
    if longer and skill != PHASELOCK:  # (Phaselock ends on its own timers, not on the skill's)
        # Buzz Axe Rampage sets its start time again once the axe is in the hand
        secs = _skill(skill).InitialDuration * longer
        c.later(2.5 if skill == BUZZAXE else 0.0, lambda: _run["skill"] == skill and _add_time(pc, secs))
    if skill != PHASELOCK and (_grade(pc, RUIN) or _grade(pc, CONVERGE)):
        enemy = _target()
        if enemy is not None:
            _strike(pc, enemy)


def _unleak() -> None:
    """Bore (bullets go through enemies) adds 1 each time it starts and never takes it back: the game's own slip."""
    pc, me = game.pc(), game.pawn()
    if pc is None or me is None or _on[0]:
        return
    if not any(s.Definition is not None and s.Definition.Name == "Bore" for s in pc.GetSkillManager().ActiveSkills):
        me.ShouldBulletsPenetrateEnemies = 0


def _ended() -> None:
    _run["skill"] = ""


def _killed(melee: bool) -> None:
    pc, me, skill = game.pc(), game.pawn(), _run["skill"]
    if pc is None or me is None or not skill or skill == PHASELOCK or not me.IsActionSkillRunning():
        return
    more = sum(secs * _grade(pc, path) for path, (own, secs, only) in KILL_TIME.items() if own != skill and (melee or not only))
    more = min(more, MAX_EXTRA - _run["extra"])
    if more > 0:
        _run["extra"] += more
        _add_time(pc, more)
    if g := _grade(pc, SWEETRELEASE):
        full, now = float(me.GetMaxHealth()), float(me.GetHealth())
        if now > 0:
            me.SetHealth(min(full, now + full * ORB_HEAL * g * (2.0 if now < full / 2 else 1.0)))


def _safe(fn: Any, *args: Any) -> None:
    def run() -> None:
        if not _on[0]:
            return
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            logging.warning(f"[Randomized Vault Hunter] links {fn.__name__}: {exc!r}")

    c.later(0.0, run)  # next frame: nothing from inside the game's own skill or death code


def _on_started(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    if args.Skill is not None and c.same(obj, game.pawn()):
        _safe(_started, args.Skill._path_name())


def _on_ended(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    if c.same(obj, game.pawn()):
        _safe(_ended)


def _on_died(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    if _run["skill"] and args.Killer is not None and c.same(args.Killer, game.pc()):
        kind = args.DamageType
        _safe(_killed, kind is not None and "Melee" in kind.Name)


HOOKS = (
    ("WillowGame.WillowPawn:ActionSkillStarted", _on_started),
    ("WillowGame.WillowPawn:ActionSkillEnded", _on_ended),
    ("WillowGame.WillowAIPawn:Died", _on_died),
)
NAME = "random_vault_links"


# ---------------------------------------------------------------- on / off

def enable() -> None:
    _data(True)
    for func, fn in HOOKS:
        remove_hook(func, Type.POST, NAME)
        add_hook(func, Type.POST, NAME, fn)
    _on[0] = True


def disable() -> None:
    _on[0] = False
    _run["skill"] = ""
    for func, _fn in HOOKS:
        remove_hook(func, Type.POST, NAME)
    _data(False)
    c.later(1.0, _unleak)  # the skills themselves are gone a tick after the tree is put back
