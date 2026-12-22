"""
Class mods for the Randomized Vault Hunter: each one boosts random skills out of the six trees. Game thread only.

A class mod stays exactly the item the game made (its own shipped definition and parts), so the save file never holds
anything of ours. Only the live object is changed: which skills its slots boost, by how much, the skill that does the
boosting while it's worn, and its card. The picks come from the item's own id, so it's the same class mod after a save,
a drop or a sale, and with the mode off it's the normal one again.
"""

from __future__ import annotations

import colorsys
import hashlib
import math
import random
import re
import time
from typing import Any

import unrealsdk
from unrealsdk import logging
from unrealsdk.hooks import Block, Type, add_hook, prevent_hooking_direct_calls, remove_hook

from . import engine as game
from . import state, tree

HOOK = "random_vault_coms"
WORN = 2            # EquippedItems: the class mod's slot
MOST = 6            # the game's own best roll
TEMPLATE = "GD_Siren_Skills.SkillGradeModifiers.Ward"
TEMPLATE_CARD = "GD_AttributePresentation.Skills_Siren.AttrPresent_Ward"

# ---------------------------------------------------------------- what can be rolled

# Never on a class mod: The Nth Degree makes every (9 - points)th hit bounce to another enemy, and a bounce counts as a
# hit. With 8 points every hit bounces, for ever: the game freezes.
LEFT_OUT = {"GD_Tulip_Mechromancer_Skills.EmbraceChaos.TheNthDegree"}
# Chances for a bullet to bounce on: at 100% it never stops. The most a class mod adds, so five points and it stay at 80%.
# (Only class mods raise skills: no relic, shield or grenade of the game does.)
CAPS = {
    "GD_Tulip_Mechromancer_Skills.BestFriendsForever.CloseEnough": 3,   # 10% a point
    "GD_Siren_Skills.Cataclysm.ChainReaction": 5,                       # 8% a point
}

_boosts: dict[str, tuple[str, str]] = {}   # skill -> its "+ grade" attribute and that one's line on the card (paths)
_grade_attrs: dict[str, bool] = {}         # attribute path -> it raises a skill


def _skill_of(attr: Any) -> str:
    """The skill an attribute raises the grade of ("" if it does something else)."""
    values = attr.ValueResolverChain
    if len(values) != 1 or values[0] is None or str(getattr(values[0], "PropertyName", "")) != "Grade":
        return ""
    for r in attr.ContextResolverChain:
        if r is not None and r.Class.Name == "SkillAttributeContextResolver":
            return ".".join(n for n in map(str, r.AssociatedSkillPathName.PathComponentNames) if n != "None")
    return ""


def _is_boost(attr: Any) -> bool:
    path = attr._path_name()
    if path not in _grade_attrs:
        _grade_attrs[path] = bool(_skill_of(attr))
    return _grade_attrs[path]


def _make_boost(skill: Any, path: str) -> Any:
    """The attribute for a skill no shipped class mod raises (made once, kept, never part of an item's definition)."""
    like = unrealsdk.find_object("InventoryAttributeDefinition", TEMPLATE)
    name = "RandomVault_" + path.replace(".", "_")
    full = f"{like.Outer._path_name()}.{name}"
    attr = tree._find("InventoryAttributeDefinition", full)
    if attr is None:
        attr = unrealsdk.construct_object("InventoryAttributeDefinition", like.Outer, name, tree.KEEP, like)
        who, which = like.ContextResolverChain
        mine = unrealsdk.construct_object("SkillAttributeContextResolver", attr, "Skill", tree.KEEP, which)
        names = path.split(".")
        mine.AssociatedSkillPathName.PathComponentNames = ["None"] * (6 - len(names)) + names
        mine.AssociatedSkillPathName.IsSubobjectMask = 0
        attr.ContextResolverChain = [who, mine]
        attr.ValueResolverChain = list(like.ValueResolverChain)
    return attr


def _make_card(skill: Any, path: str, attr: Any) -> Any:
    """Its line on the card, with the skill's real name (the game's own ones still have some working titles)."""
    like = unrealsdk.find_object("AttributePresentationDefinition", TEMPLATE_CARD)
    name = "RandomVault_" + path.replace(".", "_")
    card = tree._find("AttributePresentationDefinition", f"{like.Outer._path_name()}.{name}")
    if card is None:
        card = unrealsdk.construct_object("AttributePresentationDefinition", like.Outer, name, tree.KEEP, like)
    card.Description = f"{skill.SkillName} Skill"
    card.Attribute = attr
    return card


def _prepare() -> None:
    """Which attribute and card line go with each skill of the trees. ~20 ms, once."""
    if _boosts:
        return
    tree.load_all()
    attrs: dict[str, Any] = {}
    for a in unrealsdk.find_all("InventoryAttributeDefinition"):
        skill = _skill_of(a).lower()
        if skill and "RandomVault_" not in a.Name:
            attrs.setdefault(skill, a)
    found: dict[str, tuple[str, str]] = {}
    for h in tree.HUNTERS:
        for path in tree.skills(h):
            skill = unrealsdk.find_object("SkillDefinition", path)
            if skill.MaxGrade <= 1 or path in LEFT_OUT:
                continue   # one point is all it can use; the game's class mods leave those out too
            attr = attrs.get(path.lower()) or _make_boost(skill, path)
            attr.ObjectFlags |= tree.KEEP
            card = _make_card(skill, path, attr)
            found[path] = (attr._path_name(), card._path_name())
    _boosts.update(found)


def rollable() -> tuple[str, ...]:
    """The skills a class mod can have (paths)."""
    _prepare()
    return tuple(_boosts)


# ---------------------------------------------------------------- one class mod

def _is_ours(com: Any, pc: Any) -> bool:
    """One the character can wear (others are left alone: they're for another character)."""
    d = com.DefinitionData.ItemDefinition
    return d is not None and bool(d.PlayerClassRequirementMet(pc))


def picks(com: Any, count: int) -> list[str]:
    """This class mod's skills. By id and name, so a longer or shorter list of skills later on barely changes them."""
    dd = com.DefinitionData
    seed = f"{int(dd.UniqueId) & 0xFFFFFFFF}/{dd.ItemDefinition.Name}/"
    return sorted(_boosts, key=lambda p: hashlib.blake2b((seed + p).encode(), digest_size=8).digest())[:count]


def _boost_slots(com: Any) -> list[int]:
    out = []
    for i, s in enumerate(com.AttributeSlots):
        if s.AttributeToModify is not None and s.bActivated and _is_boost(s.AttributeToModify):
            out.append(i)
    return out


def _add_slot(com: Any, amount: float) -> int | None:
    """A white class mod has no skill: give it one, the way the game writes them."""
    free = next((i for i, s in enumerate(com.AttributeSlots) if s.AttributeToModify is None), None)
    if free is None:
        return None
    s = com.AttributeSlots[free]
    s.SlotName = "Skill1"
    s.bExternalSlot = s.bRunEffectsAsSkill = s.bActivated = s.bEnforceMinimumGrade = True
    s.EffectGrade = 1
    s.ModifierType = 2   # MT_PostAdd
    s.ComputedModifierValue = amount
    skill = com.RuntimeAttributeSlotSkill
    if skill is None:
        skill = com.RuntimeAttributeSlotSkill = unrealsdk.construct_object("SkillDefinition", com)
    value = unrealsdk.make_struct("AttributeInitializationData", BaseValueConstant=1.0, BaseValueScaleConstant=amount)
    skill.SkillEffectDefinitions.append(unrealsdk.make_struct(
        "SkillEffectData", AttributeToModify=unrealsdk.find_object("InventoryAttributeDefinition", TEMPLATE),
        bIncludeSelfAsTarget=True, ModifierType=2, BaseModifierValue=value,
        GradeToStartApplyingEffect=1, PerGradeUpgradeInterval=1,
    ))
    s.AttributeToModify = unrealsdk.find_object("InventoryAttributeDefinition", TEMPLATE)
    return free


def rolled(com: Any) -> dict[str, int]:
    """The skills a class mod boosts right now, and by how much."""
    return {_skill_of(com.AttributeSlots[i].AttributeToModify): int(com.AttributeSlots[i].ComputedModifierValue)
            for i in _boost_slots(com)}


def roll(com: Any) -> None:
    """Fresh from the game -> boosting skills of the six trees. Not while it's worn (see _redo)."""
    slots = _boost_slots(com)
    if not slots:
        new = _add_slot(com, 1.02 + min(2, max(0, int(com.ExpLevel)) // 20))
        if new is None:
            return
        slots = [new]
    rng = random.Random(int(com.DefinitionData.UniqueId) & 0xFFFFFFFF)
    skill = com.RuntimeAttributeSlotSkill
    effects = {e.AttributeToModify._path_name(): e for e in skill.SkillEffectDefinitions if e.AttributeToModify is not None}
    todo, boosts = [], []
    for i, path in zip(slots, picks(com, len(slots)), strict=True):
        s = com.AttributeSlots[i]
        amount = float(s.ComputedModifierValue)
        amount += max(1, min(MOST, CAPS.get(path, MOST), int(amount) + rng.choice((-1, 0, 0, 1)))) - int(amount)
        boosts.append((path, int(amount)))
        todo.append((s, effects.get(s.AttributeToModify._path_name()), amount, _boosts[path]))
    for s, effect, amount, (attr_path, _) in todo:
        s.AttributeToModify = attr = unrealsdk.find_object("InventoryAttributeDefinition", attr_path)
        s.ComputedModifierValue = amount
        if effect is not None:
            effect.AttributeToModify = attr
            effect.BaseModifierValue.BaseValueScaleConstant = amount
    com.CacheItemCard()
    # the game only knows the card lines of the item's own class
    lines = com.ItemCardModifierStats
    text = [(amount, unrealsdk.find_object("AttributePresentationDefinition", card)) for _, _, amount, (_, card) in todo]
    for i, (amount, card) in enumerate(text):
        line = unrealsdk.make_struct("ModifierValuePresentationData", AttributePresentation=card, ModifierValue=amount, bShouldDisplay=True)
        if i < len(lines):
            lines[i] = line
        else:
            lines.append(line)
    for s, *_ in todo:
        s.bIncludeInModifierText = True
    com.RarityLevel = RARITY
    name = _make_name(com, boosts)
    if len(_named) >= MEMORY:   # the oldest ones go (an item that's still there gets its name again at the next load)
        for old in list(_named)[:MEMORY // 4]:
            del _named[old]
    _named[int(com.DefinitionData.UniqueId)] = (str(com.DefinitionData.ItemDefinition.Name), name)
    _titles.add(name)


# ---------------------------------------------------------------- names

# Two first and two last words per skill. The strongest boost gives the first word, the next one the last; which of the
# two is up to the item's id. With one skill the last word comes from another skill of the same hunter.
WORDS = {
    "Ward": ("Bubbly", "Padded", "Umbrella", "Cushion"),
    "MindsEye": ("Squinty", "Psychic", "Eyeball", "Monocle"),
    "Flicker": ("Twitchy", "Sparky", "Lightbulb", "Candle"),
    "Accelerate": ("Speedy", "Hasty", "Courier", "Express"),
    "SweetRelease": ("Soothing", "Juicy", "Smoothie", "Spa Day"),
    "Foresight": ("Fateful", "Foretold", "Horoscope", "Tarot"),
    "Suspension": ("Floating", "Hovering", "Balloon", "Hammock"),
    "Wreck": ("Wrecked", "Crashing", "Car Crash", "Bulldozer"),
    "ChainReaction": ("Bouncing", "Linked", "Pinball", "Domino"),
    "Quicken": ("Impatient", "Restless", "Stopwatch", "Espresso"),
    "LifeTap": ("Thirsty", "Leeching", "Mosquito", "Bloodbank"),
    "Reaper": ("Hooded", "Morbid", "Scythe", "Coffin"),
    "LockedandLoaded": ("Loaded", "Primed", "Reload", "Ammo Box"),
    "Inconceivable": ("Absurd", "Baffling", "Paradox", "Fluke"),
    "Incite": ("Angry", "Provoked", "Riot", "Stampede"),
    "ImYourHuckleberry": ("Fruity", "Duelling", "Huckster", "Sixgun"),
    "AllInTheReflexes": ("Jumpy", "Nimble", "Reflex", "Flinch"),
    "LastLonger": ("Endless", "Tireless", "Marathon", "Encore"),
    "MoneyShot": ("Rich", "Pricey", "Payday", "Jackpot"),
    "DivergentLikness": ("Twin", "Matching", "Copycat", "Clone"),
    "LayWaste": ("Wasteful", "Trashy", "Landfill", "Dumpster"),
    "YippeeKiYay": ("Yeehaw", "Rowdy", "Rodeo", "Cowpoke"),
    "KeepItPipingHot": ("Steaming", "Piping", "Teapot", "Burrito"),
    "GetSome": ("Greedy", "Grabby", "Buffet", "Seconds"),
    "HeadShot": ("Headless", "Brainy", "Migraine", "Haircut"),
    "FastHands": ("Fidgety", "Slippery", "Juggler", "Pickpocket"),
    "KillingBlow": ("Final", "Fatal", "Last Word", "Goodnight"),
    "Killer": ("Deadly", "Rude", "Hitman", "Payback"),
    "Ambush": ("Sneaky", "Lurking", "Surprise", "Backstab"),
    "Grim": ("Gloomy", "Grumpy", "Raincloud", "Funeral"),
    "RisingShot": ("Rising", "Climbing", "Elevator", "Staircase"),
    "Followthrough": ("Swinging", "Nonstop", "Backswing", "Home Run"),
    "Fearless": ("Fearless", "Reckless", "Daredevil", "Stuntman"),
    "Innervate": ("Nervy", "Sprinting", "Getaway", "Jitters"),
    "Ready": ("Ready", "Eager", "Boot Camp", "Drill"),
    "Impact": ("Smashing", "Blunt", "Meteor", "Sledge"),
    "Preparation": ("Prepared", "Packed", "Lunchbox", "Checklist"),
    "Sentry": ("Watchful", "Guarding", "Lookout", "Nightlight"),
    "MetalStorm": ("Stormy", "Metallic", "Hailstorm", "Mosh Pit"),
    "Pressure": ("Stressed", "Squeezed", "Deadline", "Kettle"),
    "Willing": ("Willing", "Gutsy", "Volunteer", "Thumbs Up"),
    "Battlefront": ("Muddy", "Dug-In", "Trench", "Barricade"),
    "QuickCharge": ("Charged", "Plugged", "Charger", "Battery"),
    "Onslaught": ("Raging", "Storming", "Warpath", "Bum Rush"),
    "Resourceful": ("Thrifty", "Handy", "Toolbox", "Duct Tape"),
    "CloseEnough": ("Sloppy", "Wobbly", "Ricochet", "Good Try"),
    "CookingUpTrouble": ("Spicy", "Simmering", "Kitchen", "Chili"),
    "TheBetterHalf": ("Halved", "Half-Full", "Sidekick", "Soulmate"),
    "Myelin": ("Rubber", "Insulated", "Wetsuit", "Oven Mitt"),
    "SmallerLighterFaster": ("Tiny", "Pocket", "Snack Size", "Keychain"),
    "UnstoppableForce": ("Runaway", "Rolling", "Boulder", "Train"),
    "PreshrunkCyberpunk": ("Shrunken", "Cyber", "Laundry", "Mohawk"),
    "TypecastIconoclast": ("Rebel", "Dramatic", "Drama Club", "Poser"),
    "20PercentCooler": ("Chilly", "Frosty", "Popsicle", "Sunglasses"),
    "MadeOfSternerStuff": ("Stern", "Rugged", "Principal", "Brick Wall"),
    "BloodfilledGuns": ("Bloody", "Dripping", "Squirt Gun", "Waterpark"),
    "FeedTheMeat": ("Meaty", "Hungry", "Meatball", "Barbecue"),
    "FuelTheFire": ("Gassy", "Flammable", "Bonfire", "Gas Can"),
    "BloodBath": ("Soaked", "Bathing", "Bathtub", "Rubber Duck"),
    "EmbraceThePain": ("Painful", "Bruised", "Bear Hug", "Paper Cut"),
    "NumbedNerves": ("Numb", "Sedated", "Novocaine", "Pillow"),
    "ThrillOfTheKill": ("Giddy", "Thrilling", "Joyride", "Coaster"),
    "BoilingBlood": ("Boiling", "Feverish", "Hot Tub", "Stew"),
    "StripTheFlesh": ("Peeled", "Skinless", "Buzzsaw", "Peeler"),
    "ElementalElation": ("Elated", "Zapped", "Fireworks", "Disco"),
    "NervousBlood": ("Nervous", "Shaky", "Blood Test", "Stagefright"),
    "ElementalEmpathy": ("Caring", "Huggy", "Therapist", "Group Hug"),
}
MEMORY = 20000   # names kept
_named: dict[int, tuple[str, str]] = {}   # UniqueId -> (item definition, name), of every class mod seen
_titles: set[str] = set()


def _make_name(com: Any, boosts: list[tuple[str, int]]) -> str:
    rng = random.Random(f"{int(com.DefinitionData.UniqueId) & 0xFFFFFFFF}/name")
    order = [p for p, _ in sorted(boosts, key=lambda b: -b[1])]
    first = WORDS[order[0].rsplit(".", 1)[1]]
    if len(order) > 1:
        last = WORDS[order[1].rsplit(".", 1)[1]]
    else:
        same = order[0].split(".", 1)[0][:9]   # the hunter's packages
        last = WORDS[rng.choice([p for p in _boosts if p.startswith(same) and p != order[0]]).rsplit(".", 1)[1]]
    return f"{first[rng.randrange(2)]} {last[2 + rng.randrange(2)]}"


def name_of(com: Any) -> str:
    """Our name of a class mod ("" if it has none)."""
    dd = com.DefinitionData
    known = _named.get(int(dd.UniqueId))
    return known[1] if known is not None and known[0] == dd.ItemDefinition.Name else ""


def _on_name(_obj: Any, args: Any, _ret: Any, _func: Any) -> Any:
    """Every name of an item on a card, a list, a pickup line."""
    known = _named.get(int(args.DefData.UniqueId))
    if known is None or not _on(game.pc()) or args.DefData.ItemDefinition is None or args.DefData.ItemDefinition.Name != known[0]:
        return None
    return Block, known[1]


def _on_own_name(obj: Any, args: Any, _ret: Any, _func: Any) -> Any:
    """The skill screen asks a class mod for the first part of its name."""
    if not args.bPrefixOnly or obj.Class.Name != "WillowClassMod" or not _on(game.pc()):
        return None
    name = name_of(obj)
    return (Block, name) if name else None


HUD_PART = "RandomVault_ClassModName"
_on_hud = [0]   # UniqueId of the class mod whose name the HUD shows (0: the game's own)


def _hud_name(pc: Any) -> bool:
    """The line under the level on the HUD shows a name part's text: ours says the name (never part of the item)."""
    info, pawn = pc.PlayerReplicationInfo, game.pawn()
    if info is None or pawn is None or pawn.Class.Name != "WillowPlayerPawn":
        return False
    worn = pawn.EquippedItems[WORN]
    ours = worn is not None and worn.Class.Name == "WillowClassMod" and _on(pc)
    name = name_of(worn) if ours else ""
    if not name:
        _on_hud[0] = 0
        return False
    outer = unrealsdk.find_object("AttributePresentationDefinition", TEMPLATE_CARD).Outer
    part = tree._find("ItemNamePartDefinition", f"{outer._path_name()}.{HUD_PART}")
    if part is None:
        part = unrealsdk.construct_object("ItemNamePartDefinition", outer, HUD_PART, tree.KEEP)
    part.PartName = name
    info.ClassModNamePart = part
    movie = pc.GetHUDMovie()
    if movie is not None:
        movie.CachedClassModNamePart = None   # it looks again
    _on_hud[0] = int(worn.DefinitionData.UniqueId)
    return True


def _on_worn(obj: Any, _args: Any, _ret: Any, _func: Any) -> Any:
    """The game puts the class mod's own name part back (it checks every frame): not while ours is right."""
    try:
        if obj != game.pc():
            return None
        if _on_hud[0]:
            pawn, part = obj.Pawn, obj.PlayerReplicationInfo.ClassModNamePart
            worn = pawn.EquippedItems[WORN] if pawn is not None and pawn.Class.Name == "WillowPlayerPawn" else None
            if worn is not None and int(worn.DefinitionData.UniqueId) == _on_hud[0] and part is not None and part.Name == HUD_PART:
                return Block
        return Block if _hud_name(obj) else None
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] class mod name: {exc!r}")
        return None


# ---------------------------------------------------------------- rarity: gold with a rainbow

RARITY = 505          # a level the game has no items of (506: the rainbow ones of Commander Lilith)
GOLD = (255, 204, 40)
GLINT = (255, 240, 150)
ROUND = 5.0           # seconds for an open card's gold and rainbow
GOLDEN = 0.55         # of which gold
READABLE = 135        # the least brightness (0-255) of the name in its rainbow
STEP = 0.1            # seconds between two colours of an open card
_next: dict[int, float] = {}   # open card -> its next colour


def _globals() -> Any:
    return unrealsdk.find_class("WillowGlobals").ClassDefaultObject.GetWillowGlobals().GetGlobalsDefinition()


def _rarity(on: bool) -> None:
    """Our entry in the game's list of rarities, there while the mode is on."""
    levels = _globals().RarityLevelColors
    for i in range(len(levels) - 1, -1, -1):
        if int(levels[i].MinLevel) == RARITY:
            del levels[i]
    if on:
        new = unrealsdk.unreal.WrappedStruct(levels[0]._type)
        new.MinLevel = new.MaxLevel = RARITY
        new.Color.R, new.Color.G, new.Color.B = GOLD
        new.Color.A = 255
        new.DropLifeSpanType = 3   # stays as long as a legendary
        new.RarityRating = 7       # the rainbow rating: the game calls SetColor every frame for an open card, and gives the big beam
        levels.append(new)


def _colour() -> int:
    """An open card right now: gold with a glint for a good half of the round, then once through the rainbow."""
    at = (time.monotonic() / ROUND) % 1.0
    if at < GOLDEN:
        glint = max(0.0, math.sin(at / GOLDEN * math.pi)) ** 40
        r, g, b = (v + (w - v) * glint for v, w in zip(GOLD, GLINT, strict=True))
    else:
        hue, sat, val = colorsys.rgb_to_hsv(*(v / 255 for v in GOLD))
        r, g, b = (v * 255 for v in colorsys.hsv_to_rgb((hue + (at - GOLDEN) / (1 - GOLDEN)) % 1.0, sat, val))
        dim = max(0.0, READABLE - (0.299 * r + 0.587 * g + 0.114 * b))   # deep blue can't be read on the dark card
        r, g, b = (v + (255 - v) * dim / (255 - READABLE + dim) for v in (r, g, b))
    return (int(r) << 16) + (int(g) << 8) + int(b)


def _on_card(obj: Any, args: Any, _ret: Any, _func: Any) -> Any:
    """The game wants to give an open rainbow card its next colour: ours is gold first of all."""
    title = str(args.Title)
    if title not in _titles:
        return None
    now, key = time.monotonic(), obj._get_address()
    if now >= _next.get(key, 0.0):
        _next[key] = now + STEP
        try:
            getattr(obj, "__SetTitle")(
                args.Manufacturer, title, _colour(), args.TypeIcon, args.ElementalIcon, args.bIsReadied)
        except Exception as exc:  # noqa: BLE001
            logging.error(f"[Randomized Vault Hunter] class mod card: {exc!r}")
            _titles.discard(title)   # the game's own colours then
            return None
    return Block


def _on_card_open(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    _next.clear()   # the new card gets its colour at once


BEAM = "RandomVault_Beam"


def _on_beam(obj: Any, args: Any, _ret: Any, _func: Any) -> None:
    """A pickup's beam goes on or off. The game gives the rainbow rating its rainbow beam: a wider gold one goes around it."""
    com = obj.Inventory
    if com is None or com.Class.Name != "WillowClassMod" or int(com.RarityLevel) != RARITY:
        return
    try:
        old = next((c for c in obj.Components if c is not None and c.Name == BEAM), None)
        if old is not None:
            obj.DetachComponent(old)
        if args.PSys is None:
            return
        beam = old or unrealsdk.construct_object("ParticleSystemComponent", obj, BEAM)
        beam.SetTemplate(args.PSys)
        beam.SetVectorParameter("RColor", unrealsdk.make_struct("Vector", X=1.0, Y=0.72, Z=0.1))
        beam.SetScale3D(unrealsdk.make_struct("Vector", X=3.0, Y=3.0, Z=1.6))   # wider and higher: gold around the rainbow
        obj.AttachComponent(beam)
        beam.SetActive(True)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] class mod beam: {exc!r}")


def _redo(com: Any, pc: Any, ours: bool) -> None:
    """Back to the game's own version, then (ours) rolled again. Also right for the one being worn."""
    pawn = game.pawn()
    worn = pawn is not None and pawn.Class.Name == "WillowPlayerPawn" and pawn.EquippedItems[WORN] == com
    if not worn:
        _remake(com, ours)
        return
    driving = pawn.Controller is None   # in a vehicle the game can't tell whose it is
    if driving:
        pawn.Controller = pc
    try:
        com.RemoveAllExternalAttributeEffects()
        com.DeactivateAttributeSlotSkill()
        try:
            _remake(com, ours)
        finally:
            com.ApplyAllExternalAttributeEffects()
            com.ActivateAttributeSlotSkill()
    finally:
        if driving:
            pawn.Controller = None


def _empty(com: Any) -> None:
    """Take the skill slots out: the game only fills in what a slot changes when it's empty."""
    for i in _boost_slots(com):
        s = com.AttributeSlots[i]
        s.AttributeToModify = None
        s.SlotName = "None"
        s.bActivated = False
        s.EffectGrade = 0
        s.ComputedModifierValue = 0.0
    skill = com.RuntimeAttributeSlotSkill   # a white one's is only ours: the game would keep what's in it
    effects = skill.SkillEffectDefinitions if skill is not None else ()
    for i in range(len(effects) - 1, -1, -1):
        if effects[i].AttributeToModify is not None and _is_boost(effects[i].AttributeToModify):
            del effects[i]


def _remake(com: Any, ours: bool) -> None:
    _empty(com)
    com.InitializeAttributeSlots(True)
    com.CacheItemCard()
    com.RarityLevel = com.CalculateItemRarityLevel()
    if ours:
        roll(com)


def _all(pc: Any) -> list[Any]:
    return [c for c in unrealsdk.find_all("WillowClassMod")
            if not c.Name.startswith("Default__") and not c.bDeleteMe and c.DefinitionData.ItemDefinition is not None and _is_ours(c, pc)]


# ---------------------------------------------------------------- new ones

NAMES = {"maya": "Siren", "salvador": "Mercenary", "zero": "Assassin", "axton": "Soldier", "gaige": "Mechromancer", "krieg": "Psycho"}
PLACES = {"gaige": "GD_Tulip_ItemGrades.ClassMods.", "krieg": "GD_Lilac_ClassMods.BalanceDefs."}
BASE = "GD_ItemGrades.ClassMods."


def _our_kind(balance: str, hunter: str) -> str:
    """The same kind of class mod (rarity, DLC) for the hunter being played."""
    name = NAMES[hunter]
    short = "Merc" if hunter == "salvador" else name
    if ".BalDef_ClassMod_Aster_" in balance:
        return f"GD_Aster_ItemGrades.ClassMods.BalDef_ClassMod_Aster_{short}"
    if ".BalDef_ClassMod_Lobelia_" in balance:
        return f"GD_Lobelia_ItemGrades.ClassMods.BalDef_ClassMod_Lobelia_{short}_05_Legendary"
    tier = re.search(r"_(0\d_\w+)$", balance)
    return f"{PLACES.get(hunter, BASE)}BalDef_ClassMod_{name}_{tier[1] if tier else '03_Rare'}"


def _on(pc: Any) -> bool:
    """The mode is on for this character, also while it's still loading in."""
    if pc is None:
        return False
    if state.is_on():
        return True
    e = state.entry(pc)
    return bool(e and e.get("on"))


def _on_make(obj: Any, args: Any, _ret: Any, func: Any) -> Any:
    """A new class mod for another hunter becomes one of the same kind for this one."""
    if obj.Class.Name != "WillowClassMod" or args.InBalanceDef is None:
        return None
    try:
        pc = game.pc()
        h = tree.hunter_of(pc) if _on(pc) else None
        if h is None:
            return None
        have = args.InBalanceDef._path_name()
        want = _our_kind(have, h.key)
        balance = tree._find("ClassModBalanceDefinition", want) if want != have else None
        if balance is None:
            return None
        source = balance
        while source is not None and not len(source.Manufacturers):
            source = source.BaseDefinition
        makers = [m.Manufacturer for m in source.Manufacturers] if source is not None else []
        if makers and args.InManufacturer not in makers:
            args.InManufacturer = random.choice(makers)
        args.InBalanceDef = balance
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] class mod for this hunter: {exc!r}")
        return None
    with prevent_hooking_direct_calls():
        func(args)
    return Block


def _on_remade(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """One that is built again with other parts (the loot randomizer) starts without our skills."""
    if obj.Class.Name != "WillowClassMod":
        return
    try:
        if _on(game.pc()):
            _empty(obj)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] class mod rebuild: {exc!r}")


def _on_made(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """Every class mod the game puts together: drops, shops, rewards, from the save, a copy of another one."""
    if obj.Class.Name != "WillowClassMod":
        return
    try:
        pc = game.pc()
        if _on(pc) and obj.DefinitionData.ItemDefinition is not None and _is_ours(obj, pc):
            _prepare()
            roll(obj)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] class mod roll: {exc!r}")


# ---------------------------------------------------------------- kill skill icons
# The game shows the first five invested kill skills while they run. The six trees have eleven: more clips for the rest,
# to the right of the game's own five, and all of them a bit smaller from the ninth on.

ICONS = "p1.instinctbar.rush"
FIVE, ROOM = 5, 8
RIGHT, PITCH, SIZE = -27.5, 30.9, 42.0   # the first icon's place, the step to the next one (leftwards), their scale
KILL_SKILL = 3                           # SkillDefinition.SkillType
_shown = [0]


def _kill_skills(pc: Any) -> list[Any]:
    return [r.Definition for r in pc.PlayerSkillTree.Skills
            if r.Definition is not None and r.Grade > 0 and int(r.Definition.SkillType) == KILL_SKILL and r.Definition.SkillIcon is not None]


def _add_icons(movie: Any, count: int) -> bool:
    """The clips the game doesn't have. True if they were all there already (a new one takes its icon a frame later)."""
    there = True
    for i in range(FIVE + 1, count + 1):
        if not movie.GetVariableNumber(f"{ICONS}{i}._xscale"):
            movie.Invoke(f"{ICONS}1.duplicateMovieClip", [tree._val(f"rush{i}"), tree._val(300 + i)])
            movie.SingleArgInvokeS(f"{ICONS}{i}.gotoAndStop", "none")
            there = False
    return there


def _text_end(movie: Any, name: str) -> float:
    """Where the class mod's name ends on the HUD (p1's units). The game's font is measured by eye: the clip can't be asked."""
    wide = sum(5.5 if ch in " iIljtrf-" else 13.0 if ch in "mwMW" else 9.7 for ch in name) / 1.5
    size = movie.GetVariableNumber("p1.levelClassMod._xscale") / 100
    return movie.GetVariableNumber("p1.levelClassMod._x") + size * (wide / 0.7 - 11.9)


def _place_icons(movie: Any, count: int, name: str = "") -> None:
    """Rightmost first, like the game. With a name: moved right as far as it takes to clear it."""
    step = min(1.0, ROOM / max(1, count))
    right = RIGHT + PITCH * max(0, min(count, ROOM) - FIVE)
    if name and abs(movie.GetVariableNumber("p1.instinctbar._y") - movie.GetVariableNumber("p1.levelClassMod._y")) < 20:
        bar = movie.GetVariableNumber("p1.instinctbar._xscale") / 100
        first = movie.GetVariableNumber("p1.instinctbar._x") + bar * (right - PITCH * step * (count - 1) + 8)
        need = _text_end(movie, name) + 5 - first
        if 0 < need < 260:
            right += need / bar
    for i in range(1, count + 1):
        movie.SetVariableNumber(f"{ICONS}{i}._x", right - PITCH * step * (i - 1))
        movie.SetVariableNumber(f"{ICONS}{i}._xscale", SIZE * step)
        movie.SetVariableNumber(f"{ICONS}{i}._yscale", SIZE * step)


def _show_icons(movie: Any, pc: Any) -> None:
    skills = _kill_skills(pc)
    part = pc.PlayerReplicationInfo.ClassModNamePart
    name = str(part.PartName) if part is not None else ""
    if len(skills) <= FIVE:
        _place_icons(movie, max(1, len(skills)), name)
        _shown[0] = FIVE
        return
    if not _add_icons(movie, len(skills)):
        from . import engine as common

        common.later(0.1, _late_icons)
        return
    _place_icons(movie, len(skills), name)
    for i, skill in enumerate(skills, 1):
        movie.SingleArgInvokeS(f"{ICONS}{i}.gotoAndStop", "on")
        movie.SingleArgInvokeS(f"{ICONS}{i}.setIconClip", skill.SkillIcon.GetPathForLoadMovie())
    _shown[0] = len(skills)


def _late_icons() -> None:
    pc = game.pc()
    movie = pc.GetHUDMovie() if pc is not None and state.is_on() else None
    if movie is not None and int(movie.bCachedKillSkillsEnabled) == 1 and _add_icons(movie, len(_kill_skills(pc))):
        _show_icons(movie, pc)


def _hide_icons(movie: Any) -> None:
    for i in range(FIVE + 1, _shown[0] + 1):
        movie.SingleArgInvokeS(f"{ICONS}{i}.gotoAndStop", "none")
        movie.SingleArgInvokeS(f"{ICONS}{i}.killSkillPulseOut.gotoAndPlay", "go")


_was = [False]


def _on_icons_pre(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    _was[0] = int(obj.bCachedKillSkillsEnabled) == 1


def _on_icons(obj: Any, _args: Any, _ret: Any, _func: Any) -> None:
    """The game just showed or hid its five (it's asked at every kill: only a change matters)."""
    on = int(obj.bCachedKillSkillsEnabled) == 1
    pc = obj.WPCOwner
    if on == _was[0] or pc is None or pc.PlayerSkillTree is None:
        return
    try:
        if on:
            _show_icons(obj, pc)
        else:
            _hide_icons(obj)
    except Exception as exc:  # noqa: BLE001
        logging.error(f"[Randomized Vault Hunter] kill skill icons: {exc!r}")


TOGGLE = "WillowGame.WillowHUDGFxMovie:ToggleKillSkills"
_HOOKS = (
    ("WillowGame.WillowItem:InitializeInventory", Type.PRE, _on_make),
    ("WillowGame.WillowItem:InitializeInternal", Type.PRE, _on_remade),
    ("WillowGame.WillowItem:InitializeInternal", Type.POST, _on_made),
    ("WillowGame.WillowItem:GenerateHumanReadableNameFromDefinitionParts", Type.PRE, _on_name),
    ("WillowGame.WillowItem:GenerateHumanReadableName", Type.PRE, _on_own_name),
    ("WillowGame.WillowPlayerController:UpdateClassModNamePart", Type.PRE, _on_worn),
    ("WillowGame.ItemCardGFxObject:RegisterRainbowCardToHUD", Type.PRE, _on_card_open),
    ("WillowGame.ItemCardGFxObject:SetColor", Type.PRE, _on_card),
    ("WillowGame.WillowPickup:SetInteractParticles", Type.POST, _on_beam),
    (TOGGLE, Type.PRE, _on_icons_pre),
    (TOGGLE, Type.POST, _on_icons),
)


def _sweep(ours: bool) -> None:
    pc = game.pc()
    if pc is None:
        return
    for com in _all(pc):
        try:
            _redo(com, pc, ours)
        except Exception as exc:  # noqa: BLE001
            logging.error(f"[Randomized Vault Hunter] class mod {com.Name}: {exc!r}")


def enable() -> None:
    """Every class mod from now on, and the ones already here."""
    _prepare()
    for func, kind, cb in _HOOKS:
        remove_hook(func, kind, HOOK)
        add_hook(func, kind, HOOK, cb)
    _rarity(True)
    pc = game.pc()
    if _on(pc):
        _sweep(True)
        _hud_name(pc)


def disable() -> None:
    """The normal class mods again."""
    for func, kind, _ in _HOOKS:
        remove_hook(func, kind, HOOK)
    pc = game.pc()
    movie = pc.GetHUDMovie() if pc is not None and _shown[0] else None
    if movie is not None:
        _hide_icons(movie)
        _place_icons(movie, FIVE)
    _shown[0] = 0
    _sweep(False)
    _named.clear()
    _titles.clear()
    if pc is not None and _on_hud[0]:
        pc.UpdateClassModNamePart(pc.GetClassModNamePart())
        if (hud := pc.GetHUDMovie()) is not None:
            hud.CachedClassModNamePart = None   # it looks again
    _on_hud[0] = 0
    _rarity(False)
