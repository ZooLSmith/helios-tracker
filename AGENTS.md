# Helios Tracker (Borderlands 2 mod)

This repo holds **Helios Tracker**, a live web map mod for Borderlands 2, built with the
[Python SDK](https://bl-sdk.github.io/developing/) (unrealsdk / pyunrealsdk + `mods_base` mod manager).
The mod itself is the `helios_tracker/` package: read `.agent/spec.md` (the spec) and
`.agent/notes.md` when working on it
(`.agent/design.md`: design wishes not built yet, and why). See
`.agent/references.md` for the game's layout, installed SDK version, APIs and
useful links. The Pre-Sequel: `.agent/presequel.md`; Borderlands 1: `.agent/bl1.md`.

Machine paths live in `project.json` (repo root, gitignored; from `project.example.json`): never
hard-code one. What needs a path names its key; `<game>` in the docs is `game.path`, `<repo>` this
repo's root.

Helios Tracker draws nothing in game: everything it shows is on the page. The one exception, the user's call: the
updater speaks through the game's own UI (its dialog box, its bottom-left message - `ui_utils`), never drawn by us.

**This PC's setup**: if `_work/dev/` exists (gitignored: the maintainer's machine), read `_work/dev/AGENTS.md` too -
how the mod is checked, reloaded, probed, released and published there, the repository and the website.

## Layout

```
bl2-helios-tracker/
├── AGENTS.md                             # this file (CLAUDE.md: a pointer to it, for Claude Code)
├── README.md, LICENSE                    # the public repo's front page; GPL-3.0
├── .github/workflows/nexus.yml           # each GitHub release uploaded to Nexus Mods
├── project.example.json                  # template of project.json: this machine's paths
├── .agent/                               # everything for agents / devs (never in the mod folder):
│   ├── spec.md                           #   the mod's spec
│   ├── notes.md                          #   findings about the game's objects
│   ├── design.md                         #   design wishes not built yet, and why
│   ├── references.md                     #   game layout, SDK facts, API notes
│   ├── presequel.md                      #   the mod in the Pre-Sequel: what works, what was seen
│   ├── bl1.md                            #   the mod in Borderlands 1 (the original): the same
│   ├── profiles.md                       #   the game profiles: how each game's differences are handled
│   └── architecture.md                   #   what's wrong beyond the profiles (stalls, caches, modules)
├── tools/                                # offline_check.py, project.py (reads project.json),
│                                         # link_mod.py, build_sdkmod.py + use_sdkmod / use_dev.bat,
│                                         # release.py, fake_release.py (the updater's test server)
└── helios_tracker/                       # the mod (Python package + web/ page)
    ├── __init__.py                       # builds + registers the mod (build_mod)
    ├── pyproject.toml                    # mod metadata (name, version, authors, description)
    ├── games/                            # the game profiles: bl2/ the base (its parts, files/), tps.py,
    │                                     # aodk.py, bl1/ (its parts, files/) - .agent/profiles.md
    ├── formats/                          # the file formats, no game (UE3 packages, Scaleform, fonts, images)
    └── collector.py, inspector.py...     # the main code (no game named), gamework.py (the files worker)
```

## Conventions

- Target the **current SDK (v3.x, Python 3.14)**, i.e. `mods_base` / `unrealsdk` APIs.
  Do **not** write legacy-style mods (`from ..ModMenu import SDKMod`, `unrealsdk.RegisterHook`) —
  those only run via `legacy_compat`.
- Use `mods_base`: `build_mod()`, `@hook(...)`, `*Option` classes for configurability, `@keybind`.
- **Game text only**: names shown for game things (objects, enemies, items, parts...) come from the game
  (its localized properties / functions, in the game's language) or we don't have them - then the
  technical name prettified and marked as a guess ("Fire Barrel ?"). No glossaries / mapping tables of
  object names. The page's own UI labels are ours to translate.
  That fallback is the thing's **own** object name, as is: no heuristics to make a nicer one (walking to an
  owner object, stripping prefixes / suffixes picked to fit the cases at hand - the user: "don't make stuff up, no
  hacks no guessing"; a nameless level-up effect first came out "Level Up Naturally ?" that way).
- **US English** in everything players read (the page's `en.js`, the mod's English in `i18n.py`, the README, the
  site's `en.js` and heads): color, centered, gray, favorite... - not colour, centred. (The `{n} %` spacing is
  on purpose: font issues.)
- **Game differences: in `games/` and `web/js/game.js`, nowhere else** (`.agent/profiles.md`: the rules, the why,
  how to add one). One profile per game, picked once at the mod's boot (`games.pick()`), a set of parts by domain
  (world, missions, items, objects, pawns, shops, skills, assets, ui): Borderlands 2's are the base, another game
  subclasses only the parts that differ. The main code calls `games.GAME.<part>.<method>()` and doesn't know other ways
  exist: no branch on a game, no comment naming another game's way (its why lives in its override) - `offline_check`
  greps for it, and checks every game's parts keep BL2's public methods. A system a game lacks is a feature it doesn't
  list (`games.OXYGEN in games.GAME.features`: the work skipped; a page layer's `needs: "oxygen"`: its row hidden);
  another way of doing a job is a method, never a feature ("if the else does something, it's a method"). A game's
  file decoding is its own too (`games/<game>/files/`, the formats shared in `formats/`; the worker runs a job naming
  its `*_job` function). No `hasattr` / `try_` / `getattr(args, ..., default)` to guess which game it is, no
  `game === "tps"` on the page: those hide real failures (a property gone missing in BL2 would just read as "another
  game" - a part's failure is logged, once per method and exception type). The page gets the profile's key and
  features in the level message; its own per-game data (rarity tiers, a currency's sign) is `game.js`'s `gameData()`.
  Each override says what showed the difference (a probe, a log).
- **Game enums by name**: unrealsdk's enums are int-based, `str(value)` is the number ("0"), not
  "DMGSURFACE_Generic" - a string test silently never matches. Compare through `getattr(v, "name", v)`
  (inspector.py `_enum_name`); in offline_check fake them with `enum.IntEnum`, not strings.
- **Dev overlays**: anything drawn on the canvas from `PostRender` renders in front of the console (a
  console-state check doesn't help): give it an auto-timeout (~15 s) and a short, blind-typeable off
  command (`pyexec <mod>/off.py`), said before it runs.
- **Page refreshes follow the Refresh rate setting** (Settings, `view.motion`: Updates only / N fps / Smooth - it's
  there to keep the GPU and Windows' compositor quiet next to the game): anything on the page that changes by itself
  (a countdown, a live value, an animation step) is updated from the frames - a `refresh...(now)` called at the end
  of `draw.js`'s frame (like `refreshPlayerInfo`, `refreshShops`), throttled inside (e.g. 250 ms), writing the
  DOM only when the text changed. Never its own `setInterval` / `setTimeout` loop: that runs at its own rate whatever
  the setting says (the shops' countdown first did - the user caught it). `offline_check` fails on any timer that
  isn't in its short allowlist (the frame scheduler, the settings save, the reconnect retry, the cutscene clock: the
  one exception - no game updates reach the page while a video plays, so frames would freeze it); a new one needs a
  reason there.
- **Settings go in the group of what they change** (the Settings tab's headings): **Who** = about the tracked player
  (Follow, Rotate to their heading), **Map** = how the map is drawn (colours, opacity, markers, 3D view, coordinates),
  **Panels** = the interface. A new option next to the last one added is the trap (the 3D view first landed under Who,
  by Rotate - the user caught it, and not the first time).
- **offline_check: unique names**: `check_helios_tracker()` is one very long function; a new test
  block's variables share its scope - reusing a name (`later`, `gun`) broke asserts far below twice.
  Use specific names (`card_gun`, `later_shot`) and grep before introducing one.
- Release format: `.sdkmod` = a renamed zip containing `helios_tracker/...`, without the dev files
  (`reload.py`, `.cache/`, logs). Agent / dev docs live at the root, never inside `helios_tracker/`.
- Edit scripts containing backslash escapes must be written to a file first: shell heredocs (even
  quoted ones, through some agent shells) can turn `\\` into `\`, which once wrote NUL bytes into a
  source file.
- **Line endings: keep each file's own.** The repo mixes CRLF and LF files and git converts nothing (`core.autocrlf`
  false): an edit script's Python `read_text` / `write_text` turns a file into CRLF on Windows (text mode) - whole
  files then show as rewritten in the diff (it happened to 8 files once). Scripts edit bytes (`read_bytes` /
  `write_bytes`) or open with `newline=""`; check `git diff --stat` for a file suddenly "all changed" before committing. Git Bash's `sed -i` does it the other way: a CRLF file
  written back LF (it happened to two files once).
