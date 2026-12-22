# Randomized Vault Hunter for Borderlands 2

The best skills of all six Vault Hunters on one character. Every time you use your action skill, you get a random hunter's.

![One hunter per page, and all six at once](images/skills.jpg)

## How it works

- **Six skill trees, one for each hunter,** with 16 skills each picked from popular builds. [See the full list](SKILLS.md).
- **Every skill you put points in works all the time.** Krieg's Bloodsplosion still goes off while you're Gunzerking.
- **Your action skill is random every time:** Phaselock, Gunzerking, Decepti0n, Sabre Turret, Deathtrap or Buzz Axe Rampage. Phaselock only comes up when there's an enemy to lock on to.
- **You see what you're using,** like Salvador's second gun and Krieg's axe, on whichever character you play.
- **Class mods are random too.** While it's on, the ones that drop have random skills from the six trees, their own names and a gold and rainbow rarity.
- You get 2 skill points per level, so you can't have everything.
- On the skill screen, flip through the hunters with **A** and **D** or the mouse wheel. **Q** shows all six at once.

![Gunzerking and Buzz Axe Rampage on Maya](images/actions.jpg)

## Options

| Option | Default | What it does |
|---|---|---|
| Randomized Vault Hunter on | Off | Turns it on for the character you're playing. It stays on for that character until you turn it off. |
| Skill points per level | 2 | 1 to 10. 2 fills about 40% of the trees by level 80. |
| New characters start randomized | Off | Every new character you make has it on from level 1. |

You can also set a key for **Randomized Vault Hunter on / off** in the game's key bindings.

## Requirements

- Borderlands 2 on PC, with the Vault Hunters you want to play as (their DLC)
- The Python SDK mod manager: [willow2-mod-manager](https://github.com/bl-sdk/willow2-mod-manager/releases/latest)

## Installation

### 1. Install the mod manager (skip this if you already have it)

1. Install the Microsoft Visual C++ Redistributable: [vc_redist.x86.exe](https://aka.ms/vs/17/release/vc_redist.x86.exe).
2. Download `willow2-sdk.zip` from the [willow2-mod-manager releases page](https://github.com/bl-sdk/willow2-mod-manager/releases/latest). Don't download the "Source code" files.
3. Open your game folder. In Steam: right-click the game, then **Manage → Browse local files**. The default is `C:\Program Files (x86)\Steam\steamapps\common\Borderlands 2`.
4. Extract everything in the zip straight into the game folder so the folders merge. If it asks to overwrite files, say yes.
5. Start the game. You should see a new **MODS** option on the main menu.

The official guide with pictures and a video is on the [SDK mod database](https://bl-sdk.github.io/).

### 2. Install Randomized Vault Hunter

1. Download **`randomized_vault_hunter.sdkmod`** from the [latest release](../../releases/latest).
2. Put it in the **`sdk_mods`** folder inside your game folder. Don't unzip it.
3. Start the game, open **MODS**, select **Randomized Vault Hunter** and enable it.
4. Load your character, open the mod's options in the pause menu and turn on **Randomized Vault Hunter on**.

## Uninstall

Turn **Randomized Vault Hunter on** off first, so your own build comes back, then disable the mod in the MODS menu or delete `randomized_vault_hunter.sdkmod` from the `sdk_mods` folder.

## Your save is safe

The save file always gets your real skills and points. The randomized build is kept in the `sdk_mods/settings` folder. Back up your saves anyway, like with any mod.

## Notes

- Made for single player. Co-op hasn't been tested.
- In third person you only see one gun while Gunzerking.
- It can't run at the same time as [Dual Class](https://github.com/oreotestgit/Borderlands2-Dual-Class) or [Hunter Shift](https://github.com/oreotestgit/Borderlands2-Hunter-Shift). Turning it on turns those off for that character.
- Found a problem? [Open an issue](../../issues).

A fan-made mod, not affiliated with or endorsed by Gearbox Software or 2K.
