"""
Offline sanity check (plain Python, no game): imports helios_tracker with fake SDK modules, runs
its collectors against fake objects, extracts real tactical maps from the game's packages, serves
the page over HTTP and runs the page's JS modules under Node.

    python tools/offline_check.py

Catches import errors, typos and broken page modules - not in-game behaviour.
"""

import sys
import types
from pathlib import Path

import project

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# region Fake SDK


def _install_fakes() -> None:
    u = types.ModuleType("unrealsdk")
    for n in ("find_object", "find_enum", "make_struct", "construct_object", "load_package"):
        setattr(u, n, lambda *a, **k: None)
    u.find_all = lambda *a, **k: []
    hooks = types.ModuleType("unrealsdk.hooks")
    hooks.Type = type("Type", (), {"PRE": 0, "POST": 1, "POST_UNCONDITIONAL": 2})
    hooks.Block = object
    hooks.add_hook = hooks.remove_hook = lambda *a, **k: None
    unreal = types.ModuleType("unrealsdk.unreal")

    class WeakPointer:
        def __init__(self, o=None):  # noqa: ANN001, ANN204
            self.o = o

        def __call__(self):  # noqa: ANN204
            return self.o

        def replace(self, o):  # noqa: ANN001, ANN202
            self.o = o

    unreal.WeakPointer = WeakPointer
    unreal.UObject = unreal.BoundFunction = unreal.WrappedStruct = object
    u.hooks, u.unreal = hooks, unreal
    sys.modules.update({"unrealsdk": u, "unrealsdk.hooks": hooks, "unrealsdk.unreal": unreal})

    mb = types.ModuleType("mods_base")

    class Opt:
        def __init__(self, identifier, value=None, **kw):  # noqa: ANN001, ANN003, ANN204
            self.identifier, self.value = identifier, value
            self.__dict__.update(kw)

    class Nested(Opt):
        def __init__(self, identifier, children=(), **kw):  # noqa: ANN001, ANN003, ANN204
            super().__init__(identifier, None, children=children, **kw)

    mb.BoolOption = mb.SliderOption = mb.SpinnerOption = mb.DropdownOption = mb.ButtonOption = mb.HiddenOption = Opt
    mb.NestedOption = mb.GroupedOption = Nested
    def fake_hook(*a, **k):  # marks what it decorates: every hook must be in build_mod's list (checked)
        def mark(f):
            f._helios_hook = a[0] if a else True
            return f
        return mark
    mb.hook = fake_hook
    mb.build_mod = lambda **k: types.SimpleNamespace(**k)
    mb.Library = type("Library", (), {})
    mb.Mod = object
    mb.EInputEvent = types.SimpleNamespace(IE_Pressed=0, IE_Released=1, IE_Repeat=2)

    class FakeGame:  # mods_base.Game: the current game (a test switches it: FakeGame.current)
        current = types.SimpleNamespace(name="BL2")

        @classmethod
        def get_current(cls):  # noqa: ANN206
            return cls.current
    mb.Game = FakeGame

    class PC:
        class Pawn:
            DrivenVehicle = None

            def IsInjured(self):  # noqa: ANN202, N802
                return False

            def IsActionSkillRunning(self):  # noqa: ANN202, N802
                return False

        MyWillowPawn = Pawn()
        bViewingThirdPersonMenu = False
        SkillCooldownPool = types.SimpleNamespace(
            Data=types.SimpleNamespace(CurrentValue=12.3456, ConsumptionRate=1.0, ConsumptionRateModifierStack=[]),
        )
        WorldInfo = types.SimpleNamespace(TimeSeconds=100.0)
        ActionSkillTime = -1.0  # not running

        def GetActionSkillDuration(self):  # noqa: ANN202, N802
            return 24.0 if 0 <= self.ActionSkillTime < 1 else 0.0
        ExpPool = types.SimpleNamespace(Data=types.SimpleNamespace(CurrentValue=77851.0))
        PlayerReplicationInfo = types.SimpleNamespace(ExpLevel=12, ExpPointsNextLevelAt=78861)

        def GetExpPointsRequiredForLevel(self, level):  # noqa: ANN001, ANN202, N802
            return 70000

        def GetHUDMovie(self):  # noqa: ANN202, N802
            return ("hud", None)

    mb.get_pc = lambda **k: PC()
    mb.ENGINE = types.SimpleNamespace(GetCurrentWorldInfo=lambda: None)
    sys.modules["mods_base"] = mb
    uu = types.ModuleType("ui_utils")  # (the updater's dialog / bottom-left message: game UI, nothing to run here)
    uu.OptionBox = uu.OptionBoxButton = lambda *a, **k: types.SimpleNamespace(show=lambda *a: None, **k)
    uu.show_coop_message = uu.hide_coop_message = lambda *a: None
    sys.modules["ui_utils"] = uu


# endregion


GAME_COOKED = project.cooked_dir()  # project.json's game; None: the game file checks are skipped

# Run as an ES module: node test.mjs <web dir> <image file> <record channel scenarios (JSON)>
PAGE_TEST_JS = """
import fs from "node:fs";
import crypto from "node:crypto";
import path from "node:path";
import { pathToFileURL } from "node:url";
const [web, imageFile, recordsFile] = process.argv.slice(2);
const load = (file) => import(pathToFileURL(path.join(web, file)).href);
// Every module of the page: resolves each import (paths and names) and runs its top level, which
// must not touch the DOM (main.js's start() does the hookup)
const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
  e.isDirectory() ? walk(path.join(dir, e.name)) : e.name.endsWith(".js") ? [path.relative(web, path.join(dir, e.name))] : []);
const modules = walk(web);
for (const file of modules) await load(file);
const { decodeTexture } = await load("js/dxt.js");
const { worldToMap, mapToWorld, yawToAngle, largestFreeRect } = await load("js/geo.js");
// Follow: the largest part of the screen no panel covers (1600 x 900; the panel top-left, the inspector right)
const panel = { left: 12, top: 12, right: 268, bottom: 700 }, drawer = { left: 1208, top: 12, right: 1588, bottom: 888 };
const freeRects = [largestFreeRect(1600, 900, []), largestFreeRect(1600, 900, [panel]),
  largestFreeRect(1600, 900, [panel, drawer]), largestFreeRect(1600, 900, [{ ...panel, bottom: 60 }, drawer])];
const { prettyRaw, nameText } = await load("js/model.js");
const rgba = decodeTexture("PF_DXT5", 468, 512, fs.readFileSync(imageFile));
const level = { center: [-3072, -10240], upp: 128, north: 0 };
// probe_map2 samples (Sanctuary): world -> map px measured from the minimap
const samples = [[10635.4, 5702.0, 124.54, -107.11], [7093.2, -2801.0, 58.11, -79.46]];
let err = 0, back = 0;
for (const [x, y, mx, my] of samples) {
  const [a, b] = worldToMap(level, x, y);
  err = Math.max(err, Math.hypot(a - mx, b - my));
  for (const north of [0, 90]) { // map -> world undoes world -> map; the north offset moves nothing (notes.md)
    const turned = { ...level, north };
    const [wx, wy] = mapToWorld(turned, ...worldToMap(turned, x, y));
    back = Math.max(back, Math.hypot(wx - x, wy - y));
    const [ta, tb] = worldToMap(turned, x, y);
    err = Math.max(err, Math.hypot(ta - mx, tb - my));
  }
}
const right = yawToAngle(level, 16384);
const raw = ["BullymongPile", "WillowAIPawn", "Fire_Barrel02", "WillowInteractiveObject", "Willowtree"].map(prettyRaw)
  .concat([nameText({ n: "Zer0" })]);
// Settings: the old one-key-per-setting storage carries over; saved values are validated
const { merge, fromLegacy } = await load("js/settings.js");
const { LAYERS, LAYER_GROUPS, LAYER_SETTINGS, layerNameKey, lootLayer, rarity, setRarityTable } = await load("js/model.js");
const legacy = { "layer.enemy": false, "layer.loot": false, labels: true, height: false, zoom: 2.5, smooth: false, lang: "fr", tab: "skills" };
const migrated = merge(fromLegacy((k, d) => (k in legacy ? legacy[k] : d)));
const checked = merge({ layers: { enemy: { on: "yes", size: 999, floors: "nope", bogus: 1 }, nosuch: {} },
  view: { follow: 1, motion: 15 }, ui: { openLayers: ["loot", 3], drawer: { k: "mission", id: "M_Plan" } } });
const badDrawer = merge({ ui: { drawer: "player" } }).ui.drawer; // what the drawer shows: an object or nothing
// The translation keys the layer panel builds from the schema
const i18nKeys = [...LAYERS.map(layerNameKey), ...LAYERS.filter((l) => l.tip).map((l) => l.tip), ...LAYER_GROUPS.map((g) => "lgroup." + g)];
for (const [k, s] of Object.entries(LAYER_SETTINGS)) {
  i18nKeys.push("set." + k);
  if (s.tip) i18nKeys.push(s.tip);
  if (s.type === "choice" && !s.select) i18nKeys.push(...s.options.map((o) => `set.${k}.${o}`));
}
// Pickups -> layer: gear by rarity (unknown levels: misc), the rest by the collector's kind ("pk")
const lootLayers = [[1, "WillowWeapon"], [5, "WillowShield"], [500, "WillowArtifact"], [520, "WillowWeapon"], [0, "WillowClassMod"],
  [77, "WillowGrenadeMod"], [5, "WillowUsableItem"], [181, "", "cash"], [0, "WillowUsableItem", "ammo"], [171, "WillowUsableItem", "health"],
  [0, "WillowUsableItem", "bogus"], [2, "WillowUsableCustomizationItem"], [0, "WillowUsableItem", "eridium"]].map(([q, c, pk]) => lootLayer({ q, c, pk }));
// The game's rarity table (_work/dev/tools/probes/probe_rarity3.txt): 7-10 share legendary's colour entry; 503 has no name
setRarityTable({ "5": [5, "#ffb400"], "9": [7, "#ffb400"], "501": [13, "#ff9ab8"], "503": [15, "#9132c8"] });
const gameRarity = [5, 9, 501, 503].map((q) => rarity(q)).concat([lootLayer({ q: 9, c: "WillowWeapon" })]);
setRarityTable(null);
// The game (game.js: the level message's "game" and "features" - games.py): each game's own tiers and layers; a level
// message with the same game and features (in any order) isn't a change (the layers / colours not rebuilt)
const { setGame } = await load("js/game.js");
const { layerInGame } = await load("js/model.js");
const gameIds = ["loot.pearl", "loot.glitch", "loot.etech", "oxygen", "pickup.oxygen", "jumppad", "area", "fog", "enemy",
  "pickup.eridium", "vaultsymbol", "buff", "slots", "pickup.mission"];
const gameShown = () => gameIds.filter((id) => layerInGame(LAYERS.find((l) => l.id === id)));
const gameNone = gameShown(); // (before the level message: no game's own layers)
const gameSwitch = [setGame("tps", ["challenges", "discovery", "oxygen", "jumppads"]), setGame("tps", ["jumppads", "oxygen", "discovery", "challenges"])];
setRarityTable({ "501": [13, "#ff9ab8"], "6": [6, "#ca00a8"] });
const gameTps = { shown: gameShown(), glitch: rarity(501)[0], etech: lootLayer({ q: 6, c: "WillowWeapon" }) };
setGame("bl1", []);
const gameBl1 = gameShown();
// BL1's big chest: its own definition says it (no tier in its pools' names: Chest Weapons Pistols / Long Guns, Chest Ammo)
const { chestTier: gameChestTier } = await load("js/model.js");
gameBl1.push(gameChestTier({ d: "InteractiveObj_TreasureChest", loot: ["Pool_Chest_Weapons_Pistols", "Pool_Chest_Ammo"] }),
  gameChestTier({ d: "InteractiveObj_StrongBox" }));
// its rarity entry 0 (-1..1, white like entry 1): common (the wiki: common 0-4) - BL2's 0 is its beige "misc"
setRarityTable({ "0": [0, "#ffffff"], "3": [1, "#ffffff"] });
gameBl1.push(rarity(0)[0], rarity(3)[0]);
// its gear: also its one item class for shields, grenade mods, com decks (not its usable items: ammo, health)
const { isGear: gameIsGear, cardIconKey } = await load("js/model.js");
gameBl1.push(gameIsGear("WillowEquipAbleItem"), gameIsGear("WillowUsableItem"));
// card icon keys: "none" (the game's frame for no logo) and odd ones not fetched
gameBl1.push([cardIconKey("jakobs"), cardIconKey("none"), cardIconKey("None"), cardIconKey("a/b"), cardIconKey(undefined)]);
// its New-U stations: their class (game.js stationClasses) - no station word in their names ("Outpost Definition ?")
const { objectCategory: gameCategory } = await load("js/model.js");
const gameOutpost = { d: "OutpostDefinition", n: "OutpostDefinition", raw: 1, c: "EmergencyTeleportOutpost" };
gameBl1.push(gameCategory(gameOutpost));
setGame("bl2", ["challenges", "discovery", "travelhints"]);
gameBl1.push(gameCategory(gameOutpost)); // (BL2's: not a class of its - not a station by it)
const gameBl2 = { shown: gameShown(), seraph: rarity(501)[0], etech: lootLayer({ q: 6, c: "WillowWeapon" }) };
setGame("", []);
setRarityTable(null);
const gameOut = { gameNone, gameSwitch, gameTps, gameBl1, gameBl2 };
const unknownSettings = LAYERS.flatMap((l) => l.settings.filter((k) => !LAYER_SETTINGS[k]).map((k) => l.id + "." + k));
// Missions: state (available = every mission it needs done), the tree, objective states
const { missionTree, objectiveStates, missionCounts, missionAreas } = await load("js/missions.js");
const log = [
  { i: "a", num: 1, plot: 1, st: "Complete", deps: [] }, { i: "b", num: 2, plot: 1, st: "Active", deps: ["a"],
    obj: [{ c: 1 }, { c: 5 }, { c: 1, opt: 1 }], p: [1, 3], cur: [1, 2] },
  { i: "c", num: 3, plot: 1, st: "NotStarted", deps: ["b"] }, { i: "s1", num: 20, plot: 0, st: "NotStarted", deps: ["a"], kick: 1 },
  { i: "s3", num: 22, plot: 0, st: "NotStarted", deps: ["a"] },
  { i: "s2", num: 21, plot: 0, st: "NotStarted", deps: ["s1"] }, { i: "o", num: 30, plot: 0, st: "Complete", deps: [] },
  // ready to turn in (_work/dev/tools/probes/probe_turnin.txt), and a status the page doesn't know (shown by its name)
  { i: "x", num: 40, plot: 0, st: "RequiredObjectivesComplete", deps: ["gone"] }, { i: "r", num: 41, plot: 0, st: "ReadyToTurnIn", deps: [] },
  { i: "f", num: 42, plot: 0, st: "Failed", deps: [] },
  // every mission it needs done, but it waits on an objective of b (its ObjectiveDependency): locked
  { i: "w", num: 43, plot: 0, st: "NotStarted", deps: ["a"], wait: { o: "Reach the gate", m: "b" } }];
const tree = missionTree(log);
const { gameTextHtml } = await load("js/dom.js");
const { cleanGameText } = await load("js/model.js");
const gameText = [gameTextHtml("Go to [place]Sanctuary[-place].<br>Find <font color='#f00'>Roland</font> & <b>win</b><BR/><script>x</script>"),
  cleanGameText("Line one.<br>Line <i>two</i> [place]here[-place]"),
  // an area's name (Dragon Keep's Unassuming Docks, Docks_P.upk WorldDiscoveryArea_2 - the map's: data.js onAreas)
  cleanGameText('<font size="48">The Temple of Unwarranted Self Importance</font>')];
const flat = (nodes, d = 0) => nodes.flatMap((n) => [`${"-".repeat(d)}${n.m.i}:${n.state}`, ...flat(n.children, d + 1)]);
const areaLog = [{ i: "a", num: 5, st: "Complete", deps: [], area: "Sanctuary" }, { i: "b", num: 1, st: "Active", deps: [], area: "Shelf" },
  { i: "c", num: 9, st: "NotStarted", deps: [] }, { i: "d", num: 3, st: "NotStarted", deps: [], area: "Sanctuary", kick: 1 }];
const areas = missionAreas(areaLog).map((a) => `${a.area}:${a.nodes.map((n) => n.m.i).join("")}`);
const { searchMissions } = await load("js/missions.js");
const searchLog = [{ i: "a", num: 2, st: "Complete", deps: [], n: "Ménage à Liar's Berg", area: "Southern Shelf" },
  { i: "b", num: 1, st: "NotStarted", deps: ["x"], n: "Le bruit et la fourrure", area: "Southern Shelf", giver: "Hammerlock" }];
const search = ["menage", "SOUTHERN", "shelf hammer", "", "nothing"].map((q) => searchMissions(searchLog, q).map((n) => `${n.m.i}:${n.state}`).join(","));
// The player Info tab, from a pawn in the state: state, vitals, action skill, timed effects, melee cooldown
const { S } = await load("js/state.js");
const { playerInfoHtml } = await load("js/ui/playerinfo.js");
S.pawns.set("p1", { i: "p1", k: "me", h: 60, m: 100, s: 20, sm: 50, x: 0, y: 0, z: 0, r: 0,
  ak: ["a", 0.6, 12, "Gunzerking"], ps: [["Locked and Loaded - active", 3.4, 5.5]], mk: [0.5, 7.5] });
S.pawns.set("p2", { i: "p2", k: "player", h: 0, m: 100, s: 0, sm: 0, x: 0, y: 0, z: 0, r: 0, dn: 1 });
const infoHtml = [playerInfoHtml({ i: "p1", local: 1, lvl: 30, xp: [500, 1000] }), playerInfoHtml({ i: "p2" }), playerInfoHtml({ i: "gone" })];
// "Best now": doable (active / available / unknown) + locked one step away; ranked by goal, per level
const { rankMissions } = await load("js/missions.js");
const rwAt = (xp, cash, alt) => ({ "30": { xp, cash, cur: "Credits", ...(alt ? { alt } : {}) } });
const bestLog = [
  { i: "d", num: 1, st: "Complete", deps: [] },
  { i: "a", num: 2, st: "Active", deps: ["d"], obj: [{ c: 1 }, { c: 1 }], p: [1, 0], rw: rwAt(1000, 10) },
  { i: "v", num: 3, st: "NotStarted", deps: ["d"], kick: 1, obj: [{ c: 1 }, { c: 1 }, { c: 1 }], rw: rwAt(500, 400) },
  { i: "u", num: 4, st: "NotStarted", deps: ["d"], obj: [{ c: 1 }], rw: rwAt(300, 50, { xp: 2000, cash: 0 }) },
  { i: "l1", num: 5, st: "NotStarted", deps: ["a"], obj: [{ c: 1 }], rw: rwAt(100, 1) },
  { i: "l2", num: 6, st: "NotStarted", deps: ["l1"], rw: rwAt(9999, 9999) },
  // the biggest reward, but after "a": never listed above it (and its effort includes a's)
  { i: "l3", num: 13, st: "NotStarted", deps: ["a"], obj: [{ c: 1 }], rw: rwAt(9000, 0) },
  { i: "e", num: 7, st: "NotStarted", deps: ["d"], kick: 1 },
  // a DLC's first mission (needs nothing, never offered: unknown) - the ones after it stay out
  { i: "r", num: 8, st: "NotStarted", deps: [] }, { i: "rc", num: 9, st: "NotStarted", deps: ["r"], rw: rwAt(5000, 5000) },
  // DLCs: never-offered missions only once the DLC is started (x: DLC 1 not started; y: DLC 2 started by y0)
  { i: "x", num: 10, st: "NotStarted", deps: [], dlc: "DLC1", rw: rwAt(7000, 0) },
  { i: "y0", num: 11, st: "Complete", deps: [], dlc: "DLC2" }, { i: "y", num: 12, st: "NotStarted", deps: [], dlc: "DLC2" }];
const finishLog = [{ i: "f1", num: 1, st: "ReadyToTurnIn", deps: [], ml: 3, mlk: 1 }, { i: "f2", num: 2, st: "Active", deps: [], ml: 7, mlk: 1 },
  { i: "f3", num: 3, st: "NotStarted", deps: [], ml: 2 }, { i: "f4", num: 4, st: "Active", deps: [], ml: 1, mlk: 1 }];
const finish = rankMissions(finishLog, "finish", 8).rows.map((r) => `${r.m.i}:${r.score}`).join(",");
// missions the game rates hard / impossible for the player (3+ levels above): left out, counted;
// tough (1-2 above) stays
const highLog = [{ i: "ok", num: 1, st: "Active", deps: [], ml: 9, mlk: 1, rw: { "8": { xp: 100 } } },
  { i: "t2", num: 3, st: "Active", deps: [], ml: 10, mlk: 1, rw: { "8": { xp: 50 } } },
  { i: "h3", num: 4, st: "Active", deps: [], ml: 11, mlk: 1, rw: { "8": { xp: 9000 } } },
  { i: "dlc", num: 2, st: "Active", deps: [], ml: 30, mlk: 1, rw: { "8": { xp: 7890 } } },
  // locked, no level of its own (region never visited): the level of the missions it waits on
  { i: "dlcKid", num: 5, st: "NotStarted", deps: ["dlc"], rw: { "8": { xp: 9999 } } },
  { i: "okKid", num: 6, st: "NotStarted", deps: ["ok"], rw: { "8": { xp: 10 } } }];
const high = rankMissions(highLog, "effort", 8, { impossible: 5, hard: 3, tough: 1, normal: -3 });
const tooHigh = { rows: high.rows.map((r) => r.m.i), n: high.tooHigh, lv: high.minTooHigh, total: high.totalXp };
const best = Object.fromEntries(["xp", "cash", "effort"].map((g) => [g, rankMissions(bestLog, g, 30).rows.map((r) => r.m.i).join("")]));
const bestAt30 = rankMissions(bestLog, "xp", 30);
best.after = bestAt30.rows.find((r) => r.m.i === "l1").after;
best.total = bestAt30.totalXp;
best.otherLevel = rankMissions(bestLog, "xp", 12).rows.filter((r) => r.known).length;
const { missionDifficulty } = await load("js/missions.js");
const th = { impossible: 5, hard: 3, tough: 1, normal: -3 };
const difficulty = [[9, 4], [6, 4], [4, 4], [2, 4], [1, 5], [3, 0]].map(([ml, level]) => missionDifficulty({ ml }, level, th))
  .concat([missionDifficulty({ ml: 0 }, 8, th)]);
const { whereTo, isHere } = await load("js/missions.js");
const placeM = { area: "Sanctuary", map: "Sanctuary_P", tin: { a: "Southern Shelf", map: "SouthernShelf_P" }, go: { a: "Bay", map: "Bay_P" } };
const where = { active: whereTo(placeM, "active"), ready: whereTo(placeM, "ready"), available: whereTo(placeM, "available"),
  readyNoTin: whereTo({ area: "Sanctuary", map: "Sanctuary_P" }, "ready"), activeNoGo: whereTo({ area: "Sanctuary", map: "Sanctuary_P" }, "active"),
  none: whereTo({}, "active"), here: isHere(whereTo(placeM, "available"), { map: "sanctuary_p" }), notHere: isHere({ map: "Ice_P" }, { map: "Sanctuary_P" }) };
const { viaOf } = await load("js/missions.js");
const viaLog = { via: { banditslaughter_p: { v: ["The Fridge"], n: 1 } } };
where.via = viaOf({ a: "Fink's Slaughterhouse", map: "BanditSlaughter_P" }, viaLog);
where.viaNone = [viaOf({ a: "Sanctuary", map: "Sanctuary_P" }, viaLog), viaOf({ a: "x" }, viaLog), viaOf({ map: "BanditSlaughter_P" }, {})];
const { rewardFor } = await load("js/missions.js");
const rwM = { rw: { "12": { xp: 900 }, "15": { xp: 1100 } } };
const fallback = { own: rewardFor(rwM, 12), toLocal: rewardFor(rwM, 20, 15), toAny: rewardFor(rwM, 20, 30), none: rewardFor({}, 12, 15) };
const { missionItemWanted } = await load("js/missions.js");
// mission items placed ahead: shown only while their objective is to do (for) / their mission not started (gives)
const itemLog = new Map([
  ["act", { i: "act", st: "Active", obj: [{ c: 1 }, { c: 4 }, { c: 1 }], p: [1, 2, 0], cur: [1] }],
  ["new", { i: "new", st: "NotStarted" }], ["old", { i: "old", st: "Complete" }],
  ["lockedGiven", { i: "lockedGiven", st: "NotStarted", deps: ["act"] }],
  // a choice made (Dragon Keep's Ellie: the bulky armor picked, the bikini's objective still in the step): ready to turn
  // in, its other item not wanted; required objectives done, an optional one's still is
  ["chose", { i: "chose", st: "ReadyToTurnIn", obj: [{ c: 1 }, { c: 1 }], p: [0, 1], cur: [0, 1] }],
  ["optional", { i: "optional", st: "RequiredObjectivesComplete", obj: [{ c: 1 }, { c: 1 }], p: [1, 0], cur: [0, 1] }]]);
const items = [{ k: "for", i: "act", oi: 1 }, { k: "for", i: "act", oi: 2 }, { k: "for", i: "act", oi: 0 }, { k: "for", i: "new", oi: 0 },
  { k: "gives", i: "new" }, { k: "gives", i: "old" }, { k: "for", i: "nowhere", oi: 0 },
  { k: "gives", i: "lockedGiven" }, { k: "for", i: "chose", oi: 0 }, { k: "for", i: "optional", oi: 1 }]
  .map((ms) => missionItemWanted(ms, itemLog));
// the ones for later (Mission items: Upcoming): a pending objective's, a mission not picked up yet's, a locked mission's
const { missionItemLater } = await load("js/missions.js");
const { missionItemNotYet } = await load("js/missions.js");
// why (the tooltip, the panel): the locked one's missions it needs (not done), the others' reasons
const notYetWhy = [{ k: "gives", i: "lockedGiven" }, { k: "for", i: "new", oi: 0 }, { k: "for", i: "act", oi: 2 }, { k: "gives", i: "new" }]
  .map((ms) => missionItemNotYet(ms, itemLog));
const itemsLater = [{ k: "for", i: "act", oi: 1 }, { k: "for", i: "act", oi: 2 }, { k: "for", i: "act", oi: 0 }, { k: "for", i: "new", oi: 0 },
  { k: "gives", i: "new" }, { k: "gives", i: "old" }, { k: "for", i: "nowhere", oi: 0 },
  { k: "gives", i: "lockedGiven" }, { k: "for", i: "chose", oi: 0 }].map((ms) => missionItemLater(ms, itemLog));
const { look, withAlpha } = await load("js/look.js");
const { settings: lookSettings } = await load("js/settings.js");
const lookDefault = look();
lookSettings.view.bgOpacity = 140; lookSettings.view.mapOpacity = -5; lookSettings.view.uiScale = 900; lookSettings.view.panelOpacity = 3; lookSettings.view.markerScale = 1; // out of range: clamped
const lookClamped = look();
lookSettings.view.bgOpacity = 100; lookSettings.view.mapOpacity = 100; lookSettings.view.uiScale = 100; lookSettings.view.panelOpacity = 90; lookSettings.view.markerScale = 100;
const lookOut = { lookDefault, lookClamped, rgba: withAlpha("#0b1116", 0.4) };
const { objectCategory } = await load("js/model.js");
const { shownHealth, shownMaxHealth } = await load("js/model.js");
// health as the game's HUD shows it: rounded down (107.89: 107), the page's max the same (full reads full: "107 / 107")
const healthShown = [shownHealth(107.8), shownMaxHealth(107.8907), shownHealth(100), shownMaxHealth(100)].join(",");
// a label's Pre-Sequel twin (i18n.js setVariant: the level message's "game"): "group.relic.tps" - its Oz kits are BL2's
// relics' class; a label without one unchanged; no game: BL2's
const { setVariant: setGameVariant, t: tVariant } = await load("js/i18n.js");
setGameVariant("tps");
const variantWords = [tVariant("group.relic"), tVariant("currency.eridium", { n: 3 }), tVariant("group.weapon")];
setGameVariant("");
variantWords.push(tVariant("group.relic"));
// a mission's current step in its own order (m.cur: the set's ObjectiveDefinitions - the Pre-Sequel's "Marooned": Throw
// breaker, Power up jump pad, Kill Deadlift, Pick up digistruct key), in the slots it takes; the others where they are
const { objectiveStates: stepStates } = await load("js/missions.js");
const stepOrder = stepStates({ obj: [{ n: "Kill Deadlift", c: 1 }, { n: "Pick up digistruct key", c: 1 }, { n: "Use jump pad", c: 1 },
  { n: "Throw breaker", c: 1 }, { n: "Power up jump pad", c: 1 }], p: [0, 0, 1, 0, 0], cur: [3, 4, 0, 1] })
  .map((s) => `${s.o.n}:${s.state}`).join(",");
const vaultCat = objectCategory({ d: "IO_VaultRoy", n: "Vault Roy", c: "WillowInteractiveObject" })
  + "," + objectCategory({ d: "CatchARideTerminal", n: "Catch-A-Ride", c: "WillowVehicleSpawnStationTerminal" })
  + "," + objectCategory({ d: "InteractiveObj_HyperionAmmo", n: "Ammo", c: "WillowInteractiveObject", lootable: 1, lists: ["AmmoCrateLoot_Hyp"] })
  + "," + objectCategory({ d: "IO_AirDome_Bubble_On", n: "AirDome Bubble On", raw: 1, c: "WillowInteractiveObject", dome: [1687, 0] })
  + "," + objectCategory({ d: "IO_AirDome_Generator_On", n: "Air Dome Generator", c: "WillowInteractiveObject", dg: 1 })
  + "," + objectCategory({ d: "IO_OxygenCracks", n: "Oxygen Source", c: "WillowInteractiveObject", o2: 1 })
  + "," + objectCategory({ d: "IO_Geysers_Vertical", n: "Geysers Vertical", raw: 1, c: "OzPlayerJumpPad" })
  + "," + objectCategory({ d: "DrZed", n: "DrZed", raw: 1, c: "WillowInteractiveNPC" }) // (BL1's NPCs: objects)
  + "," + objectCategory({ d: "InteractiveObj_DahlEpic_LastRequests", c: "WillowInteractiveObject", lootable: 1, slots: 15,
    loot: ["Pool_EpicChest_Weapons_LongGuns", "Pool_Chest_Ammo"] }) // (no loot list: its pools say a big chest)
  + "," + objectCategory({ d: "InteractiveObject_SpeedMoxxtail", n: "Speed Moxxtail", c: "WillowInteractiveObject", buff: 1 })
  + "," + objectCategory({ d: "SlotMachine", n: "Slot Machine", c: "WillowInteractiveObject", cost: 85 })
  + "," + objectCategory({ d: "InteractiveObj_TreasureChest_Golden", c: "WillowInteractiveObject", cost: 1, lootable: 1,
    lists: ["EpicChestGoldenLoot"] }) // (costs a golden key: still a chest)
  + "," + objectCategory({ d: "InteractiveObj_Urn", c: "WillowInteractiveObject", lootable: 1, lists: ["UrnLoot"],
    loot: ["Pool_Money_1", "Pool_WeaponChest_Artifacts"] }); // (Dragon Keep's urn: its list says no chest, whatever a pool says)
// The map's click / hover pick (input.js hitAt): what the pointer is ON wins over a nearer-layer marker merely close by
// (a chest under the pointer, a pickup 10 px off: the chest); both under it: the layer (an item on its chest: the item);
// on none: the nearest centre
const { S: hitState } = await load("js/state.js");
const { hitAt } = await load("js/input.js");
const hitChest = { sx: 100, sy: 100, r: 6, kind: "chest", item: { i: "chest" } };
const hitLoot = { sx: 110, sy: 100, r: 5, kind: "loot", item: { i: "loot" } };
const hitOnLoot = { sx: 101, sy: 101, r: 5, kind: "loot", item: { i: "onChest" } };
hitState.hits = [hitChest, hitLoot];
const hitPicks = [hitAt(100, 100, 14)?.item.i];
hitState.hits = [hitChest, hitOnLoot];
hitPicks.push(hitAt(100, 100, 14)?.item.i);
hitState.hits = [hitChest, hitLoot];
hitPicks.push(hitAt(108, 112, 14)?.item.i); // (on neither: the loot's centre is the nearest)
hitState.hits = [];
const { skillStatText } = await load("js/ui/skills.js");
const shotCostOut = skillStatText({ d: "", v: 1, cur: 2, np: 1, pre: "Consumes [skill]", suf: "ammo[-skill] per shot." });
const statsOut = [
  skillStatText({ d: "Gun Damage: $NUMBER$", v: 0.06, pct: 1, fl: 1, fp: 1 }),
  skillStatText({ d: "Reload Speed: $NUMBER$", v: -0.08, pct: 1, pos: 1 }),
  skillStatText({ d: "Shield Recharge Delay: $NUMBER$", v: -0.12, pct: 1, fl: 1, fp: 1 }),
  skillStatText({ d: "Regenerates $NUMBER$ of your Max Health / sec.", v: 0.004, pct: 1, pf: 1, fl: 1, fp: 1, np: 1, pos: 1 }),
  skillStatText({ d: "Turret Duration: $NUMBER$ seconds", v: 2, pos: 1 }),
  skillStatText({ d: "Cooldown: $NUMBER$ seconds", v: 42, np: 1 }),
];
const { bonusLines } = await load("js/ui/skills.js");
const gun = (v) => ({ d: "Gun Damage: $NUMBER$", v, pct: 1, fl: 1, fp: 1 });
const bonusOut = bonusLines([
  { tiers: [{ cells: [{ g: 2, m: 5, fx: [gun(0.12)] }, { g: 0, m: 5, fxn: [gun(0.05)] }] }] },
  { skills: [{ g: 1, m: 5, fx: [gun(0.07), { d: "Melee Damage: $NUMBER$", v: 0.06, pct: 1, fl: 1, fp: 1 }] }] },
]);
// A state's compact pawn rows (data.js movingOf): full health / shield left out - the max from the description
const { movingOf } = await load("js/data.js");
const rowsOut = [movingOf(["a", 1, 2, 3], { m: 100, sm: 50 }), movingOf(["b", 1, 2, 3, 40.5, { s: 10, r: 5 }], { m: 100, sm: 50 }),
  movingOf(["c", 1, 2, 3, { rs: 2 }], {})];
// The record channels (data.js keyed): the Hub's own messages, merged as the page does - each scenario's end result
// (null: a message out of step, refused)
const { keyed } = await load("js/data.js");
const deltaOut = JSON.parse(fs.readFileSync(recordsFile, "utf-8")).map((sc, n) => {
  let whole = null;
  for (const msg of sc.messages) whole = keyed(`scenario${n}`, sc.list, msg);
  return whole;
});
// An open loot panel (data.js refreshLootDetail, on the items / pickups updates): drawn again when its pickup's item
// card arrives, not when nothing changed (it once read the pickup as a hit's wrapper - found.item - and threw)
const { refreshLootDetail } = await load("js/data.js");
let lootDetailRenders = 0;
const countLootRender = () => { lootDetailRenders += 1; };
Object.assign(S, { detail: { kind: "loot", id: "lootP" }, pickups: [{ i: "lootP", it: "lootCard" }], groundItems: new Map() });
refreshLootDetail(countLootRender); // shown, its card not read yet: drawn
refreshLootDetail(countLootRender); // nothing changed: not again
S.groundItems = new Map([["lootCard", { i: "lootCard" }]]);
refreshLootDetail(countLootRender); // its card came: again
Object.assign(S, { detail: null, pickups: [], groundItems: new Map() });
// The Layers tab's search (detail.js findThings): every word, case and accents ignored, a made-up name by its pretty
// form, an objective point by its objective; the closest first, then by name; no tracked player: no distance
const { findThings } = await load("js/ui/detail.js");
const searchThings = [
  { item: { i: "o1", n: "Marcus Munitions", x: 300, y: 400, z: 0 }, kind: "vendor" },
  { item: { i: "o2", n: "Fire_Barrel02", raw: 1, x: 10, y: 0, z: 0 }, kind: "explosive" },
  { item: { i: "p1", n: "Ménage Marcus", x: 30, y: 40, z: 0 }, kind: "npc" },
  { item: { i: "m1", objective: { n: "Talk to Marcus" }, x: 0, y: 0, z: 0 }, kind: "objective" },
  { item: { i: "o3", n: "Ammo crate", x: 0, y: 0, z: 0 }, kind: "container" }];
const foundIds = (q, at) => findThings(searchThings, q, at).map((f) => f.item.i + ":" + (f.d ?? "-"));
const foundThings = { marcus: foundIds("MARCUS", { x: 0, y: 0 }), accents: foundIds("menage", null), two: foundIds("marcus  muni", null),
  raw: foundIds("barrel", null), none: foundIds("  ", null), noAt: foundIds("marcus", null) };
// The damage log (damage/feed.js into damage/store.js): the server's messages as server.py _Events sends them - a
// catch-up (the stream's batches meanwhile waiting, one it brought skipped), a gap fetched again, a new session
// dropping everything; rows put in time order, an event linked to its hit, a player's per-second totals, expiry
const { DamageStore } = await load("js/damage/store.js");
const { createFeed } = await load("js/damage/feed.js");
const { linesHtml } = await load("js/damage/view.js");
const { recapHtml, gatherRecap } = await load("js/damage/recap.js");
const { healEntries, realtimeEntries } = await load("js/damage/realtime.js");
const { amountText: dmgAmount, amountWidth: dmgAmountWidth } = await load("js/damage/amount.js");
const { searchWords } = await load("js/damage/search.js");
const { summaryHtml } = await load("js/damage/info.js");
const { sourceColor: dmgColor, actorName: dmgActorName, playerOrder: dmgPlayerOrder } = await load("js/damage/parts.js");
const dmgHistory = {
  "s1:0": { sid: "s1", t0: 1000, seq: 2, defs: { a: { 1: { k: "me", n: "Me" }, 2: { k: "enemy", n: "Rakk" } }, w: { 1: { n: "Gun" } } },
    b: [{ q: 1, h: [[100, 1, 2, 10, 0, 1, 1, 0]] }, { q: 2, h: [[1200, 1, 2, 5, 5, 4, 1, 0]], v: [[1200, "fx+", 2, 1, 0, 1, 1]] }] },
  "s1:3": { sid: "s1", t0: 1000, seq: 5, defs: {}, b: [{ q: 4, h: [[1300, 2, 1, 2, 0, 0, 0, 0]] }, { q: 5, v: [[1400, "dead", 1, 0, -1]] }] },
  "s2:0": { sid: "s2", t0: 9000, seq: 1, defs: { a: { 1: { k: "me", n: "Me again" } } }, b: [{ q: 1, h: [[50, 1, 0, 1, 0, 0, 0, 0]] }] },
};
const dmgStore = new DamageStore(), dmgUrls = [];
let dmgSession = "s1";
const dmgSelf = new DamageStore(); // (one's own damage on oneself: not in the summary)
dmgSelf.add({ a: { 1: { k: "me", n: "Me" }, 2: { k: "enemy", n: "Rakk" } }, h: [[100, 1, 1, 500, 0, 0, 0, 0], [200, 1, 2, 5, 0, 0, 0, 0]] });
const dmgSelfSummary = summaryHtml(dmgSelf, 1000);
const dmgFeed = createFeed(dmgStore, async (url) => {
  dmgUrls.push(url);
  await new Promise((r) => setImmediate(r));
  return dmgHistory[`${dmgSession}:${url.split("=")[1]}`];
});
const dmgSettle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
dmgFeed({ sid: "s1", t0: 1000, seq: 2, catchup: 1 });
dmgFeed({ sid: "s1", b: [{ q: 2, h: [[1200, 1, 2, 5, 5, 4, 1, 0]] }, { q: 3, h: [[150, 2, 1, 3, 0, 0, 0, 0]] }] }); // (waits)
await dmgSettle();
const dmgFirst = { times: dmgStore.latest(10).map((h) => h.t), count: dmgStore.count, events: dmgStore.events.map((e) => [e.kind, e.hit]),
  dealt: dmgStore.totals(1, 0, 1999), firstSecond: dmgStore.totals(1, 0, 999), lines: linesHtml(dmgStore, 300),
  summary: summaryHtml(dmgStore, 2000), quiet: summaryHtml(dmgStore, 120000), // (the minute before 2 s / before 2 min)
  // the pane's filters (search.js, the window): every word, case ignored, a tag by its name; a time span
  searched: linesHtml(dmgStore, 300, -Infinity, Infinity, searchWords("RAKK Crit")),
  windowed: linesHtml(dmgStore, 300, 140, 1000), recap: recapHtml(dmgStore, 0, 2000, searchWords("rak"), { tab: "enemies", more: new Set() }),
  amounts: [dmgAmount(4.25), dmgAmount(99999), dmgAmount(130400), dmgAmount(1234567)],
  amountWidths: [dmgAmountWidth(99999), dmgAmountWidth(130400)], maxHit: dmgStore.maxHit };
dmgFeed({ sid: "s1", b: [{ q: 5, v: [[1400, "dead", 1, 0, -1]] }] }); // (4 missing: a gap)
await dmgSettle();
// The Recap's order (recap.js): the biggest pool first (the map pawn's "m" + "sm", kept once seen - the user), then the
// latest hit, no player cards (their tabs); a bar as wide as its pool against the biggest; an effect still going on: its
// ticks pinned on top; small rows folded, then shown; a player's tab
const dmgOrder = new DamageStore();
dmgOrder.add({ a: { 1: { k: "me", n: "Me" }, 2: { k: "enemy", n: "Psycho", m: "p2" }, 3: { k: "enemy", n: "Boss", m: "p3" } },
  w: { 1: { n: "Gun" }, 7: { n: "Pebble" }, 8: { n: "Twig" } }, e: { 3: { d: "Fire", ecol: "#ff6600" } },
  h: [[50, 1, 3, 5, 0, 0, 0, 0], [100, 1, 2, 1000, 0, 0, 1, 0], [110, 1, 2, 1, 0, 0, 7, 0], [120, 1, 2, 1, 0, 0, 8, 0],
    [300, 1, 2, 4, 0, 2, 0, 3]], v: [[290, "fx+", 2, 1, -1, 0, 5]] });
const dmgPawnsBefore = S.pawns;
S.pawns = new Map([["p2", { m: 100 }], ["p3", { m: 5000 }]]);
const dmgOrderOut = {
  order: recapHtml(dmgOrder, 0, 1000, []),
  more: recapHtml(dmgOrder, 0, 1000, [], { tab: "enemies", more: new Set([2]) }),
  me: recapHtml(dmgOrder, 0, 1000, [], { tab: 1, more: new Set() }),
};
S.pawns = new Map(); // (gone from the map: its pool kept)
dmgOrderOut.kept = recapHtml(dmgOrder, 0, 1000, []);
// Contributions (store.js contribution - design.md): slag's share of a hit its slagger's, a kill's overkill out of it
// (in the damage dealt); a heal in no damage total (its own line in the log); Realtime's cards: the dead one kept
// FADE_MS, then gone, the order by the fading score
const dmgSlag = new DamageStore();
dmgSlag.add({ a: { 1: { k: "me", n: "Me" }, 4: { k: "player", n: "Friend" }, 5: { k: "enemy", n: "Rakk" }, 6: { k: "enemy", n: "Psycho" } },
  w: { 1: { n: "Gun" } },
  h: [[100, 1, 5, 300, 0, 0, 1, 0, 0, { g: 0.5, by: [4] }], [200, 1, 5, 500, 0, 4, 1, 0, 0, { o: 400 }],
    [300, 4, 1, 588, 0, 128, 1, 0], [900, 1, 6, 50, 0, 0, 1, 0]] });
const dmgSlagRecap = gatherRecap(dmgSlag, 0, 1000);
const dmgPlayerOut = (id) => { const x = dmgSlagRecap.players.get(id); return [x.dealt, x.contrib, x.slag, x.kills, x.healed, x.taken]; };
const dmgSlagOut = {
  life: [...dmgSlag.lives.get(5).parts].map(([id, part]) => [id, ...part]), total: dmgSlag.lives.get(5).total,
  maxHit: dmgSlag.maxHit, dealt: dmgSlag.totals(1, 0, 1999), heat: [...dmgSlag.heat.values()].reduce((a, b) => a + b, 0),
  me: dmgPlayerOut(1), friend: dmgPlayerOut(4),
  live: realtimeEntries(dmgSlag, 1000, 30000).map((e) => [e.id, e.dead, e.filled]),
  later: realtimeEntries(dmgSlag, 11000, 30000).map((e) => e.id),
  recapHeals: [1, 4].map((id) => [...dmgSlagRecap.players.get(id).heals.values()].map((r) => [r.a, r.v, r.amount, r.n])),
  recapHealHtml: recapHtml(dmgSlag, 0, 1000, [], { tab: 1, more: new Set() }),
  heals: healEntries(dmgSlag, 1000, 30000).map((e) => [e.a, e.v, e.amount]),
  healsGone: healEntries(dmgSlag, 31000, 30000).length,
  lines: linesHtml(dmgSlag, 300), summary: summaryHtml(dmgSlag, 1000),
};
S.pawns = dmgPawnsBefore;
const dmgGap = { count: dmgStore.count, events: dmgStore.events.map((e) => e.kind) };
dmgStore.setKeep(1);
dmgStore.expire(2 * 60000 + 1); // (a minute kept: the first minute's block gone)
const dmgExpired = { count: dmgStore.count, events: dmgStore.events.length };
dmgSession = "s2";
dmgFeed({ sid: "s2", t0: 9000, seq: 1, catchup: 1 });
await dmgSettle();
// The players' colours by their number in the game ("o": PlayerID - the same on every page), not the page's own first; a
// respawned pawn's new id (a client) in its player's colour; no number: after, by id
const dmgColors = new DamageStore();
dmgColors.add({ a: { 1: { k: "me", n: "Me", o: 257 }, 2: { k: "player", n: "Host", o: 256 }, 3: { k: "player", n: "Host", o: 256 },
  4: { k: "player", n: "Nobody" }, 5: { k: "enemy", n: "Rakk" } }, h: [] });
const dmgColorsOut = [1, 2, 3, 4, 5].map((id) => dmgColor(dmgColors, id));
// A player reconnected (a new controller: a new id, a new number) - the one of that name already in the log (the
// user): their hits and events under their first id, one player listed, their colour kept, their map link the new pawn's
const dmgRejoin = new DamageStore();
dmgRejoin.add({ a: { 1: { k: "me", n: "Me", o: 256 }, 2: { k: "player", n: "Bob", o: 257, m: 40 }, 3: { k: "enemy", n: "Rakk" } },
  h: [[100, 2, 3, 30, 0, 0, 0, 0], [150, 1, 3, 5, 0, 0, 0, 0, 0, { g: 0.5, by: [2] }]] });
const dmgRejoinColor = dmgColor(dmgRejoin, 2);
dmgRejoin.add({ a: { 6: { k: "player", n: "Bob", o: 258, m: 77 } }, h: [[900, 6, 3, 20, 0, 0, 0, 0], [950, 1, 3, 10, 0, 0, 0, 0, 0, { g: 0.5, by: [6, 2] }]],
  v: [[960, "down", 6, 3, -1]] });
const dmgRejoinOut = { parts: [...dmgRejoin.lives.get(3).parts].map(([id, p]) => [id, p[0] + p[1] + p[2]]), players: dmgPlayerOrder(dmgRejoin),
  has6: dmgRejoin.actors.has(6), bob: dmgRejoin.actors.get(2), color: [dmgRejoinColor, dmgColor(dmgRejoin, 2), dmgColor(dmgRejoin, 6)],
  event: dmgRejoin.events.map((e) => e.actor), totals: dmgRejoin.totals(2, 0, 2000) };
// A co-op client's log (damage_client.py): the "unattributed" actor's rows in the victim's life, named by the page
const dmgClient = new DamageStore();
dmgClient.add({ a: { 1: { k: "me", n: "Me" }, 2: { k: "player", n: "Host" }, 3: { k: "enemy", n: "Rakk" }, 4: { k: "unattributed" } },
  h: [[150, 1, 3, 30, 0, 1, 0, 0], [1100, 4, 3, 70, 0, 0, 0, 0]] });
const dmgClientOut = { life: [...dmgClient.lives.get(3).parts].map(([id, p]) => [id, p[0]]), name: dmgActorName(dmgClient, 4),
  line: linesHtml(dmgClient, 10).includes(">Unattributed<") };
const damageOut = { rejoin: dmgRejoinOut, client: dmgClientOut, colors: dmgColorsOut, order: dmgOrderOut, slag: dmgSlagOut, selfSummary: dmgSelfSummary, urls: dmgUrls, first: dmgFirst, gap: dmgGap, expired: dmgExpired,
  second: { sid: dmgStore.sid, t0: dmgStore.t0, count: dmgStore.count, name: dmgStore.actors.get(1).n, rakk: dmgStore.actors.has(2) } };
const missionsOut = { deltaOut, lootDetailRenders, rowsOut, shotCostOut, bonusOut, statsOut, lookOut, vaultCat, healthShown, variantWords, stepOrder, hitPicks, items, itemsLater, notYetWhy, fallback, where, tooHigh, finish, difficulty, best, search, infoHtml, areas, gameText, story: flat(tree.story), other: flat(tree.other), counts: missionCounts(log),
  objectives: objectiveStates(log[1]).map((s) => s.state) };
console.log(JSON.stringify({ sha: crypto.createHash("sha256").update(rgba).digest("hex"), err, back, right, raw, modules, missions: missionsOut,
  migrated, checked: { enemy: checked.layers.enemy, view: checked.view, openLayers: checked.ui.openLayers, drawer: checked.ui.drawer, badDrawer }, i18nKeys, unknownSettings, lootLayers, gameRarity, gameOut, freeRects, foundThings, damageOut }));
"""


def _dxt5_rgba(w: int, h: int, data: bytes) -> bytes:
    """Reference DXT5 decoder (independent of the page's), to compare checksums."""
    import struct  # noqa: PLC0415

    def c565(c: int) -> tuple[int, int, int]:
        return ((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31

    px = bytearray(w * h * 4)
    bw = (w + 3) // 4
    for bi in range(bw * ((h + 3) // 4)):
        blk = data[bi * 16 : bi * 16 + 16]
        bx, by = bi % bw * 4, bi // bw * 4
        a0, a1 = blk[0], blk[1]
        if a0 > a1:
            al = [a0, a1] + [((6 - k) * a0 + (k + 1) * a1) // 7 for k in range(6)]
        else:
            al = [a0, a1] + [((4 - k) * a0 + (k + 1) * a1) // 5 for k in range(4)] + [0, 255]
        abits = int.from_bytes(blk[2:8], "little")
        c0, c1, cb = struct.unpack_from("<HHI", blk, 8)
        r0, r1 = c565(c0), c565(c1)
        mix = [tuple((2 * a + b) // 3 for a, b in zip(r0, r1)), tuple((a + 2 * b) // 3 for a, b in zip(r0, r1))]
        cols = [r0, r1, *mix]
        for k in range(16):
            x, y = bx + k % 4, by + k // 4
            if x < w and y < h:
                o = (y * w + x) * 4
                px[o : o + 3] = bytes(cols[(cb >> (2 * k)) & 3])
                px[o + 3] = al[(abits >> (3 * k)) & 7]
    return bytes(px)


def bl1_map_alpha(img) -> float:  # noqa: ANN001
    """The share of a rendered BGRA map image that's (mostly) opaque."""
    alpha = img.data[3::4]
    return sum(1 for a in alpha if a > 128) / len(alpha)


def check_helios_tracker() -> None:  # noqa: PLR0915
    import enum  # noqa: PLC0415
    import hashlib  # noqa: PLC0415
    import http.client  # noqa: PLC0415
    import json  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import time  # noqa: PLC0415

    import os  # noqa: PLC0415

    os.environ["HELIOS_TRACKER_LOG"] = tempfile.gettempdir() + "/helios_tracker_offline_check.log"
    import helios_tracker as m  # noqa: PLC0415
    from helios_tracker import collector as col  # noqa: PLC0415
    from helios_tracker.server import Hub, TrackerServer  # noqa: PLC0415
    from helios_tracker.games.bl2.files.tacmap import load_tactical_map  # noqa: PLC0415
    from helios_tracker import games as kind_games  # noqa: PLC0415
    from helios_tracker.util import clear_fields, field  # noqa: PLC0415

    def pickup_kind(inv: object) -> str:  # (the game's: BL2's here)
        return kind_games.GAME.items.pickup_kind(inv)
    from helios_tracker.util import reader as field_reader  # noqa: PLC0415 - ("reader": a SkillReader below)

    # Every @hook of the mod is in build_mod's hooks list (an explicit list: one left out never runs -
    # the cutscene video hook once was)
    defined = {n for n, f in vars(m).items() if getattr(f, "_helios_hook", None)}
    listed = {f.__name__ for f in m.mod.hooks}
    assert defined == listed, ("hooks defined but not in build_mod(hooks=...)", sorted(defined - listed), sorted(listed - defined))
    # "assets": what the server can serve from the game's files - the page asks for card icons only once "cards" is 1
    # (the files indexed + every kind's keys known: before, a 404 a map marker gave up on)
    from helios_tracker import assets as game_assets  # noqa: PLC0415
    from helios_tracker.games.bl2.files import gamecards as assets_cards  # noqa: PLC0415
    assets_saved = (dict(game_assets._keys), assets_cards._index)
    assets_cards._index = None
    for assets_kind in assets_cards.KINDS:
        game_assets.set_keys(assets_kind, set())
    assert json.loads(m._hub.latest("assets"))["cards"] == 0, m._hub.latest("assets")
    assets_cards.set_index({})
    for assets_kind in assets_cards.KINDS:
        game_assets.set_keys(assets_kind, {"key"})
    assert json.loads(m._hub.latest("assets"))["cards"] == 1, ("indexed, keys known: sent", m._hub.latest("assets"))
    from helios_tracker.games.bl2.files import gameicons as assets_icons  # noqa: PLC0415
    assets_textures = assets_icons._textures
    assets_icons.set_textures({})
    m._publish_assets()
    assert json.loads(m._hub.latest("assets"))["textures"] == 1, ("the textures indexed: sent", m._hub.latest("assets"))
    assets_icons._textures = assets_textures
    game_assets._keys.clear()
    game_assets._keys.update(assets_saved[0])
    assets_cards._index = assets_saved[1]

    # field(): the property looked up once per class, then read with _get_field (_work/dev/tools/probes/probe_perf.txt)
    class FakeClass:
        finds = 0

        def _get_address(self) -> int:
            return 0x1234

        def _find(self, name: str) -> str:
            if name == "Missing":
                raise ValueError("no such property")
            FakeClass.finds += 1
            return "prop:" + name

    class FakeObject:
        Class = FakeClass()

        def _get_field(self, prop: str) -> str:
            return "value of " + prop

    obj = FakeObject()
    assert [field(obj, "HealthVar") for _ in range(3)] == ["value of prop:HealthVar"] * 3 and FakeClass.finds == 1, FakeClass.finds
    try:
        field(obj, "Missing")
        raise AssertionError("a missing property must raise")
    except ValueError:
        pass
    assert field(types.SimpleNamespace(x=5), "x") == 5, "plain objects: getattr"
    clear_fields()  # a level change
    field(obj, "HealthVar")
    assert FakeClass.finds == 2, "looked up again after clear_fields()"
    read_obj = field_reader(obj)  # field() bound to one object: the same cache
    assert read_obj("HealthVar") == "value of prop:HealthVar" and read_obj("ShieldVar") == "value of prop:ShieldVar", "reader()"
    assert FakeClass.finds == 3, ("reader(): one lookup per new property", FakeClass.finds)
    assert field_reader(types.SimpleNamespace(x=6))("x") == 6, "reader(), plain objects: getattr"


    # Pickup kinds: the definition's inventory card (Presentation), resolved once per definition
    class FakeDef:
        def __init__(self, card: str) -> None:
            self.Presentation = types.SimpleNamespace(Name=card) if card else None
            self.reads = 0

        def _get_address(self) -> int:
            return id(self)

    def usable(item_def, cls: str = "WillowUsableItem"):  # noqa: ANN001, ANN202
        return types.SimpleNamespace(Class=types.SimpleNamespace(Name=cls), DefinitionData=types.SimpleNamespace(ItemDefinition=item_def))

    cards = {"WeaponAmmo_SMG": "ammo", "GrenadeAmmo": "ammo", "Credits": "cash", "Health": "health", "Something": "", "": ""}
    defs = {card: FakeDef(card) for card in cards}
    got = {card: pickup_kind(usable(d)) for card, d in defs.items()}
    assert got == cards, got
    defs["Credits"].Presentation = None  # cached: the definition isn't read again
    assert pickup_kind(usable(defs["Credits"])) == "cash"
    assert pickup_kind(usable(FakeDef("Credits"), "WillowWeapon")) == "", "gear classified as a pickup kind"
    assert pickup_kind(None) == ""
    # every currency shares the "Credits" presentation: FormOfCurrency tells them apart (probe_eridium)
    for currency, kind in (("CURRENCY_Eridium", "eridium"), ("CURRENCY_Credits", "cash"), ("CURRENCY_SeraphCrystals", "")):
        coin = FakeDef("Credits")
        coin.FormOfCurrency = types.SimpleNamespace(name=currency)
        assert pickup_kind(usable(coin)) == kind, (currency, pickup_kind(usable(coin)))

    print("helios_tracker:")
    print(f"  options: {[getattr(o, 'identifier', o) for o in m.mod.options]}")
    assert col.pretty_map_name("SouthernShelf_P") == "Southern Shelf", col.pretty_map_name("SouthernShelf_P")
    # A mission item (_work/dev/tools/probes/probe_pickups.txt, an ECHO log): named by its definition, not the class's
    # generic "Mission Item"; the mission it gives (MissionDirective) / its objective's (AssociatedMissionObjective)
    echo_mission = types.SimpleNamespace(MissionName="No Hard Feelings", _path_name=lambda: "gd_z1_nohardfeelings.M_NoHardFeelings")
    echo = types.SimpleNamespace(GetShortHumanReadableName=lambda: "Mission Item", MissionItemString="Mission Item",
                                 DefinitionData=types.SimpleNamespace(ItemDefinition=types.SimpleNamespace(
                                     ItemName="Data Log", MissionDirective=echo_mission, AssociatedMissionObjective=None)))
    assert col.item_name(echo) == "Data Log", col.item_name(echo)
    echo.Class = types.SimpleNamespace(Name="WillowMissionItem")
    assert pickup_kind(echo) == "mission", "a mission item: the Mission items layer"
    assert col.pickup_mission(echo) == {"i": "gd_z1_nohardfeelings.M_NoHardFeelings", "n": "No Hard Feelings", "k": "gives"}
    part = types.SimpleNamespace(ProgressMessage="Collect parts", Outer=echo_mission)
    echo.DefinitionData.ItemDefinition.MissionDirective, echo.DefinitionData.ItemDefinition.AssociatedMissionObjective = None, part
    assert col.pickup_mission(echo) == {"i": "gd_z1_nohardfeelings.M_NoHardFeelings", "n": "No Hard Feelings", "k": "for", "o": "Collect parts"}
    # A vehicle's boost (_work/dev/tools/probes/probe_vehicle.txt: its AfterburnerPool): [left, max], MaxValue else BaseMaxValue
    boost = col.Collector._boost
    assert boost(types.SimpleNamespace(AfterburnerPool=types.SimpleNamespace(Data=types.SimpleNamespace(CurrentValue=30.0, MaxValue=100.0))), 0.0) == [30.0, 100.0]
    assert boost(types.SimpleNamespace(AfterburnerPool=types.SimpleNamespace(Data=types.SimpleNamespace(CurrentValue=5.0, MaxValue=0.0, BaseMaxValue=50.0))), 0.0) == [5.0, 50.0]
    assert boost(types.SimpleNamespace(), 0.0) is None, "no boost pool"
    # refilling like a shield (_work/dev/tools/probes/probe_boost.txt): the delay's rest, then (max - left) / rate
    def refill(engaged=False, cur=40.0):
        pool = types.SimpleNamespace(CurrentValue=cur, MaxValue=100.0, OnIdleRegenerationRate=20.0,
                                     OnIdleRegenerationDelay=5.0, PoolIdleDelayStartTime=100.0)
        return boost(types.SimpleNamespace(AfterburnerPool=types.SimpleNamespace(Data=pool), AfterburnerEngaged=engaged), 102.0)
    assert refill() == [40.0, 100.0, 6.0], ("waiting: 3 s of delay + 60 / 20", refill())
    assert boost(types.SimpleNamespace(AfterburnerPool=types.SimpleNamespace(Data=types.SimpleNamespace(
        CurrentValue=40.0, MaxValue=100.0, OnIdleRegenerationRate=20.0, OnIdleRegenerationDelay=5.0,
        PoolIdleDelayStartTime=100.0)), AfterburnerEngaged=False), 110.0) == [40.0, 100.0, 3.0], "refilling: the rate only"
    assert refill(engaged=True) == [40.0, 100.0], "boosting: no timer"
    assert refill(cur=100.0) == [100.0, 100.0], "full: no timer"
    # A pawn's name: its balance's PlayThroughs[].DisplayName - the current playthrough's (0-based on the game
    # replication info - not the controller: it only has a function - 1-based in the entries), else the first named one;
    # nothing: ""
    brute = types.SimpleNamespace(BalanceDefinitionState=types.SimpleNamespace(BalanceDefinition=types.SimpleNamespace(PlayThroughs=[
        types.SimpleNamespace(PlayThrough=1, DisplayName="Bruiser"), types.SimpleNamespace(PlayThrough=2, DisplayName="Badass Bruiser")])))
    saved_engine = col.ENGINE
    col.ENGINE = types.SimpleNamespace(GetCurrentWorldInfo=lambda: types.SimpleNamespace(GRI=types.SimpleNamespace(CurrentPlaythrough=1)))
    tvhm = col.pawn_display_name(brute)
    col.ENGINE = types.SimpleNamespace(GetCurrentWorldInfo=lambda: None)
    unknown_pt = col.pawn_display_name(brute)
    col.ENGINE = saved_engine
    assert (tvhm, unknown_pt, col.pawn_display_name(types.SimpleNamespace())) == ("Badass Bruiser", "Bruiser", ""), (tvhm, unknown_pt)
    # The level's name as the game shows it (_work/dev/tools/probes/probe_area.txt): a list per game / DLC, each knowing its maps
    lists = [types.SimpleNamespace(Name="Default__LevelDependencyList", GetFriendlyLevelNameFromMapName=lambda m: "wrong"),
             types.SimpleNamespace(Name="LevelList", GetFriendlyLevelNameFromMapName=lambda m: {"Ice_P": "Three Horns - Divide"}.get(m, "")),
             types.SimpleNamespace(Name="AlliumTG_LevelList", GetFriendlyLevelNameFromMapName=lambda m: {"Hunger_P": "Gluttony Gulch"}.get(m, ""))]
    saved_find_all = col.unrealsdk.find_all
    col.unrealsdk.find_all = lambda cls, exact=True: lists if cls == "LevelDependencyList" else []
    names = [col.level_name(m) for m in ("Ice_P", "Hunger_P", "Nowhere_P")]
    col.unrealsdk.find_all = saved_find_all
    col._level_names.clear()
    assert names == ["Three Horns - Divide", "Gluttony Gulch", ""], names
    if GAME_COOKED is None or not GAME_COOKED.is_dir():
        print("  game files not found (project.json's game): skipping the map / server checks")
        return
    # Map images straight from the game's packages
    from helios_tracker.games.bl2.files.tacmap import load_fog  # noqa: PLC0415
    for level_name, size in {"Sanctuary_P": (468, 512), "SouthernShelf_P": (876, 1024)}.items():
        t = time.perf_counter()
        (img,) = load_tactical_map(GAME_COOKED / f"{level_name}.upk", f"UI_TacticalMap_{level_name[:-2]}.{level_name}")
        assert (img.format, img.width, img.height) == ("PF_DXT5", *size), img
        # its fog of war (_work/dev/tools/probes/dump_tacmap_movie.txt): the shared blob, placed once per discovery area
        fog = load_fog(GAME_COOKED / f"{level_name}.upk", f"UI_TacticalMap_{level_name[:-2]}.{level_name}")
        assert fog is not None and (fog.blob.format, fog.blob.width, fog.blob.bounds) == ("PF_A8R8G8B8", 64, (-128.0, 128.0, -128.0, 128.0)), fog
        want = {"Sanctuary_P": ["SANCTUARY_PWDA_1", "SANCTUARY_PWDA_0"],
                "SouthernShelf_P": ["SOUTHERNSHELF_PWDA_1", "SOUTHERNSHELF_PWDA_0", "SOUTHERNSHELF_PWDA_2", "SOUTHERNSHELF_PWDA_5", "SOUTHERNSHELF_PWDA_3"]}
        assert [n for n, _ in fog.pieces] == want[level_name], fog.pieces
        if level_name == "SouthernShelf_P":
            assert fog.pieces[1][1] == (0.640625, 0.0, 0.0, 1.04791259765625, 110.0, 143.0), fog.pieces[1]
        print(f"  {level_name}: {img.name} {img.width}x{img.height} {img.format}, bounds {img.bounds}"
              f" ({time.perf_counter() - t:.2f} s)")
    # The game's UI fonts (_work/dev/tools/probes/find_fonts.txt: Startup.upk's UI_FontsEn.FontsEn, Scaleform compacted fonts)
    # rebuilt as TrueType: every table there, the glyphs and kerning kept
    import io  # noqa: PLC0415
    import struct  # noqa: PLC0415

    # The game files' scan (gamescan.py): one pass over the packages (fonts, card icons, skill icons) in gamework's
    # subinterpreter, its cache (a temp dir here), then a second session's: from the cache, nothing scanned
    import tempfile  # noqa: PLC0415

    from helios_tracker import assets as scan_assets, gamework  # noqa: PLC0415
    from helios_tracker.games.bl2.files import gamescan  # noqa: PLC0415
    scan_tmp = tempfile.TemporaryDirectory()
    gamescan.CACHE = Path(scan_tmp.name) / "scan.json"
    gamework.ASSETS = Path(scan_tmp.name) / "assets"
    t = time.perf_counter()
    gamescan.run(GAME_COOKED)
    t_scan = time.perf_counter() - t
    assert gamescan.ready() and gamescan.CACHE.is_file()
    assert gamework.mode() == "subinterpreter", ("the scan beside the game's Python, not in it", gamework.mode())
    scanned = (dict(scan_assets.FONTS.catalogue), gamescan.packages(GAME_COOKED))
    gamescan._done.clear()
    t = time.perf_counter()
    gamescan.run(GAME_COOKED)
    t_cached = time.perf_counter() - t
    assert scan_assets.FONTS.catalogue == scanned[0] and t_cached < 1.0, ("the cache gives the same index, fast", t_cached)
    print(f"  game files scan: {len(scanned[1])} packages in {t_scan:.2f} s ({gamework.mode()}), from its cache {t_cached:.2f} s")
    t = time.perf_counter()
    font_lib = scan_assets.FONTS  # (the engine config's packages: no movie named)
    names = {s: entry[0] for s, entry in font_lib.catalogue.items()}
    assert {"willowbody": "WillowBody", "compacta-bd-bt": "Compacta Bd BT", "chintzy-cpu-brk": "Chintzy CPU BRK"}.items() <= names.items(), names
    assert font_lib.catalogue["willowbody"][1] == 293, ("the fullest WillowBody: the font library's", font_lib.catalogue["willowbody"])
    game_fonts = {s: (names[s], font_lib.get(s)) for s in ("willowbody", "compacta-bd-bt", "chintzy-cpu-brk")}  # (converted on demand)
    for slug, (_name, ttf) in game_fonts.items():
        n_tables = struct.unpack_from(">H", ttf, 4)[0]
        tags = {ttf[12 + 16 * i : 16 + 16 * i].decode() for i in range(n_tables)}
        assert ttf[:4] == b"\0\1\0\0" and {"head", "hhea", "maxp", "OS/2", "hmtx", "cmap", "loca", "glyf", "name", "post"} <= tags, (slug, tags)
    try:
        from fontTools.ttLib import TTFont  # noqa: PLC0415 - a dev check when it's installed
        body = TTFont(io.BytesIO(game_fonts["willowbody"][1]))
        glyph_a = body["glyf"][body.getBestCmap()[ord("A")]]
        assert body["maxp"].numGlyphs == 294 and glyph_a.numberOfContours == 2 and len(body["kern"].kernTables[0].kernTable) == 15, "WillowBody"
    except ImportError:
        pass
    print(f"  game fonts: {', '.join(f'{n} ({len(b) // 1024} KB)' for n, b in game_fonts.values())} ({time.perf_counter() - t:.2f} s)")
    # The skill icons (gameicons.py): the class packages' textures, as PNGs - Axton's, a DLC class's (Gaige)
    from helios_tracker.games.bl2.files import gameicons  # noqa: PLC0415
    t = time.perf_counter()  # (its index: the scan's)
    able = gameicons.icon_png("SharedSkillIcons_Soldier.SkillIcon-Able")
    assert able and able[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", able[16:24]) == (64, 64), "Able's icon"
    banner = gameicons.icon_png("SharedSkillIcons_Soldier.AAIcon-SoldierAA")
    assert banner and struct.unpack(">II", banner[16:24]) == (256, 128), "the action skill's banner"
    assert gameicons.icon_png("UI_Tulip_SharedSkillIcons_Mech.AAIcon-MechroAA"), "a texture named <movie>_I1 (Gaige's banner)"
    assert gameicons.icon_png("SharedSkillIcons_Soldier.SkillIcon-Willing"), "an icon only in Startup.upk (Willing)"
    icons = list(gameicons._index)
    assert len(icons) > 150 and any(k.startswith("ui_tulip_") for k in icons) and any(k.startswith("ui_lilac_") for k in icons), \
        ("every class's icons indexed, the DLC classes' (Gaige, Krieg) too", len(icons))
    assert gameicons.icon_png("SharedSkillIcons_Soldier.Nope") is None and gameicons.icon_png("../server.py") is None
    print(f"  skill icons: {len(icons)} indexed, Able {len(able)} bytes ({time.perf_counter() - t:.2f} s)")
    # A skill's icon path (skills.skill_icon): its SkillIcon movie's - or the Pre-Sequel's SkillIconTextureName in that
    # movie's package (its DLC classes' skills share one movie: Aurelia's "SkillIcon-Aurelia", 37 skills)
    from helios_tracker import games as icon_games  # noqa: PLC0415
    tps_icon, bl2_icon = icon_games.make_profile("TPS").skills.icon, icon_games.make_profile("BL2").skills.icon

    def icon_movie(path: str) -> types.SimpleNamespace:
        return types.SimpleNamespace(_path_name=lambda: path)
    aurelia_icon = tps_icon(types.SimpleNamespace(SkillIcon=icon_movie("SharedSkillIcons_Cro_Aurelia.SkillIcon-Aurelia"),
                                                    SkillIconTextureName="SkillIcon-Avalanche"))
    assert aurelia_icon == "SharedSkillIcons_Cro_Aurelia.SkillIcon-Avalanche", aurelia_icon
    assert bl2_icon(types.SimpleNamespace(SkillIcon=icon_movie("SharedSkillIcons_Soldier.SkillIcon-Able"))) == \
        "SharedSkillIcons_Soldier.SkillIcon-Able", "BL2: no SkillIconTextureName, the movie's path"
    assert tps_icon(types.SimpleNamespace(SkillIcon=icon_movie("SharedSkillIcons_Soldier.SkillIcon-Able"),
                                            SkillIconTextureName="None")) == "SharedSkillIcons_Soldier.SkillIcon-Able"
    assert tps_icon(types.SimpleNamespace(SkillIcon=None, SkillIconTextureName="SkillIcon-Avalanche")) == "", "no movie: none"
    gameicons._pngs.clear()
    t = time.perf_counter()
    assert gameicons.icon_png("SharedSkillIcons_Soldier.SkillIcon-Able") == able and time.perf_counter() - t < 0.2, \
        "an icon decoded once: from the disk cache next time"
    # A pickup's own icon (its PickupFlagIcon: an always-loaded texture, served by path): inline, and one whose pixels
    # are in a texture file cache (.tfc: the eridium's)
    t = time.perf_counter()
    flag_cash = gameicons.texture_by_path("fx_shared_items.Textures.ItemCards.Credits")
    flag_eridium = gameicons.texture_by_path("fx_shared_items.Textures.ItemCards.Eridium_Currency")
    assert flag_cash and struct.unpack(">II", flag_cash[16:24]) == (128, 128), "the cash pickup's icon"
    assert flag_eridium and struct.unpack(">II", flag_eridium[16:24]) == (128, 128), "the eridium's: its pixels in Textures.tfc"
    assert gameicons.texture_by_path("fx_shared_items.Nope") is None and gameicons.texture_by_path("../server.py") is None
    print(f"  pickup icons: {len(gameicons._textures)} textures indexed, cash / eridium (.tfc) ({time.perf_counter() - t:.2f} s)")
    # The item card icons (gamecards.py): the engine config's packages, the sprites labelled with the game's keys
    from helios_tracker.games.bl2.files import gamecards  # noqa: PLC0415
    from helios_tracker.formats.engine import engine_packages  # noqa: PLC0415
    card_packages = [p.name for p in engine_packages(GAME_COOKED)]
    assert "WillowGame.upk" in card_packages and card_packages[-1] == "Startup.upk", card_packages
    t = time.perf_counter()
    assert gamecards.card_png("manufacturer", "maliwan") is None, "no keys yet: none (the collector gives them)"
    scan_assets.set_keys("manufacturer", {"jakobs", "anshin", "atlas", "dahl", "gearbox", "hyperion", "maliwan", "tediore", "torgue", "vladof"})
    scan_assets.set_keys("type", {"pistol", "shotgun", "smg", "ar", "sniper", "rocket"})  # (the six weapon types' frames)
    scan_assets.set_keys("element", {"None", "Incendiary", "Shock", "Corrosive", "Explosive", "Amp"})  # (the damage types')
    maliwan, pistol = gamecards.card_png("manufacturer", "maliwan"), gamecards.card_png("type", "pistol")
    card_layers = {k: [(a.group, a.depth, a.size) for a in gamecards._choose(*k)]
                   for k in (("manufacturer", "maliwan"), ("type", "pistol"), ("element", "shock"), ("type", "shotgun"))}
    assert len(card_layers["manufacturer", "maliwan"]) == 2 and len(card_layers["type", "pistol"]) == 2, \
        ("two layers: the black outline under, the fill over", card_layers)
    assert maliwan and struct.unpack(">II", maliwan[16:24]) == (126, 29), "Maliwan's logo: its outline's size"
    assert pistol and struct.unpack(">II", pistol[16:24]) == (49, 33), "the item card's pistol (not the ammo's, 30 x 41)"
    shock = gamecards.card_png("element", "shock")
    assert shock and struct.unpack(">II", shock[16:24]) == (42, 42), "the item card's shock icon"
    card_shotgun = gamecards._choose("type", "shotgun")
    assert card_shotgun[0].group == gamecards._choose("type", "pistol")[0].group, "the shotgun from the card's type lists too"
    assert [bool(a.shape) for a in card_shotgun] == [True, False], \
        ("its outline a vector shape (drawn: _shape_rgba), its fill an atlas bitmap", card_shotgun)
    card_shotgun_png = gamecards.card_png("type", "shotgun")
    assert card_shotgun_png and struct.unpack(">II", card_shotgun_png[16:24]) == (81, 28), "the shotgun: its outline's size"
    assert gamecards.card_png("manufacturer", "../x") is None and gamecards.card_png("nope", "maliwan") is None
    assert all(a.rect[2] <= a.declared[0] and a.rect[3] <= a.declared[1] for arts in gamecards._index.values() for a in arts), \
        "every art inside its atlas (a plain image's id - the 8 x 4 scanlines, 1 - never taken for atlas 1)"
    print(f"  card icons: {len(gamecards._index)} labels from {len(card_packages)} packages ({time.perf_counter() - t:.2f} s)")
    gamework.stop()
    scan_tmp.cleanup()
    # A cutscene video's length from its Bink header (a DLC's: Captain Scarlett's intro, 65.0 s)
    real_game_dir = col.game_dir
    col.game_dir = lambda: GAME_COOKED.parent.parent
    if any((GAME_COOKED.parent.parent / "DLC" / "Orchid").glob("*/Movies/Orchid_Intro.bik")):  # (the file: the DLC's folder
        assert col.movie_length("Orchid_Intro") == 65.0, col.movie_length("Orchid_Intro")  # can be there without it)
    # (the game names some with their extension: the Marcus intro came as 'TC_Marcus.bik' - its length was lost)
    if (GAME_COOKED.parent / "Movies" / "TC_Marcus.bik").is_file():
        assert col.movie_length("TC_Marcus.bik") == col.movie_length("TC_Marcus") == 19.3, col.movie_length("TC_Marcus.bik")
    assert col.movie_length("NoSuchMovie") is None
    # BL1 (project.json's bl1, the original game): its Movies found from the game folder - no CookedPCConsole there
    if (bl1_game := project.path("bl1")) is not None and (bl1_game / "WillowGame" / "Movies" / "VoG_Transition_Movie.bik").is_file():
        col.game_dir = lambda: bl1_game
        assert col.movie_length("VoG_Transition_Movie") == 70.2, col.movie_length("VoG_Transition_Movie")
    col.game_dir = real_game_dir
    # Vector shapes -> images (swfshape.py, BL1's map): a 10 x 10 square from (5, 5) in a 20 x 20 image - inside opaque,
    # outside clear, a border at half a pixel half covered
    from helios_tracker.formats import swfshape  # noqa: PLC0415
    square_cover = swfshape._coverage([(5, 5, 5, 15), (15, 5, 15, 15)], 20, 20)
    assert square_cover[10 * 20 + 10] == 255 and square_cover[2 * 20 + 2] == 0 and square_cover[10 * 20 + 4] == 0, "a square's inside / outside"
    half_cover = swfshape._coverage([(5.5, 5, 5.5, 15), (15, 5, 15, 15)], 20, 20)
    assert half_cover[10 * 20 + 5] == 128 and half_cover[10 * 20 + 6] == 255, ("half a pixel: half its alpha", half_cover[10 * 20 + 5])
    square_shape = swfshape.Shape((5.0, 15.0, 5.0, 15.0), [(0, (41, 77, 93, 255))], [],
                                  [(0, 1, 0, [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0), (5.0, 5.0)])])
    sq_w, sq_h, sq_bgra, sq_bounds = swfshape.render([((1.0, 0.0, 0.0, 1.0, 0.0, 0.0), square_shape)], 2.0)
    assert (sq_w, sq_h, sq_bounds) == (20, 20, (5.0, 15.0, 5.0, 15.0)) and sq_bgra[(10 * 20 + 10) * 4:(10 * 20 + 10) * 4 + 4] == bytes((93, 77, 41, 255)), \
        ("a filled square, BGRA, 2 px per movie px", sq_w, sq_h, sq_bounds)
    # a line across it from a later style list (BL1's maps keep their lines there): over the fill, the fill beside it
    square_shape.lines.append((1, 1.0, (130, 173, 202, 255)))
    square_shape.edges.append((0, 0, 1, [(5.0, 10.0), (15.0, 10.0)]))
    sq_w, sq_h, sq_bgra, _ = swfshape.render([((1.0, 0.0, 0.0, 1.0, 0.0, 0.0), square_shape)], 2.0)
    assert sq_bgra[(10 * 20 + 10) * 4:(10 * 20 + 10) * 4 + 4] == bytes((202, 173, 130, 255)), "the line over the fill"
    assert sq_bgra[(4 * 20 + 10) * 4:(4 * 20 + 10) * 4 + 4] == bytes((93, 77, 41, 255)), "the fill beside the line"
    # strokes overlap (a quad per piece, a join per point): their union - no even-odd hole where two cross
    cross_cover = swfshape._coverage(swfshape._stroke([(2.0, 10.0), (18.0, 10.0)], 2.0) + swfshape._stroke([(10.0, 2.0), (10.0, 18.0)], 2.0),
                                     20, 20, nonzero=True)
    assert cross_cover[10 * 20 + 10] == 255 and cross_cover[2 * 20 + 2] == 0, "two crossing strokes: their crossing covered"
    # Borderlands 1's files (project.json's bl1, the original game): its packages (version 584: upk_bl1), a level's
    # map anchor, its map rendered from the menu movie's vector frame (bl1map.py)
    bl1_cooked = (project.path("bl1") / "WillowGame" / "CookedPC") if project.path("bl1") else None
    if bl1_cooked is not None and bl1_cooked.is_dir():
        from helios_tracker.formats import upk  # noqa: PLC0415
        from helios_tracker.games.bl1.files import bl1map  # noqa: PLC0415
        from helios_tracker.games.bl1.files.upk_bl1 import Bl1Package  # noqa: PLC0415
        bl1_tex = Bl1Package(bl1_cooked / "Packages" / "Environments" / "Env_TacticalMaps.upk")
        bl1_arena_tex = upk._texture(bl1_tex, bl1_tex.find("Arid.arid-arena", "Texture2D"))
        assert bl1_arena_tex[:3] == ("PF_DXT1", 1024, 1024) and len(bl1_arena_tex[3]) == 1024 * 1024 // 2, bl1_arena_tex[:3]
        bl1_tex.close()
        bl1_level = Bl1Package(bl1_cooked / "Maps" / "Arid" / "W_Arid_Farmstead.umap")  # (raw-stored chunks)
        assert len(bl1_level.exports) == 7722, len(bl1_level.exports)
        bl1_level.close()
        bl1_arena = Bl1Package(bl1_cooked / "Maps" / "Arid" / "Arid_Arena_Coliseum_P.umap")
        bl1_anchor = next(i for i in range(len(bl1_arena.exports)) if bl1_arena.class_name(i) == "LevelLandmarkAnchor")
        bl1_anchor_props, _ = bl1_arena.actor_properties(bl1_arena.export_data(bl1_anchor))
        assert bl1_arena.ref_path(struct.unpack("<i", bl1_anchor_props["Texture"][1])[0]) == "Env_TacticalMaps.Arid.arid-arena"
        assert bl1_anchor_props["MapFrame"][1][4:-1] == b"arid_arena" and struct.unpack("<f", bl1_anchor_props["DrawScale"][1])[0] == 13.0
        bl1_arena.close()
        (bl1_arena_img,) = bl1map.load_map(bl1_cooked, "arid_arena")
        assert (bl1_arena_img.format, bl1_arena_img.width, bl1_arena_img.height) == ("PF_A8R8G8B8", 463, 906), (bl1_arena_img.width, bl1_arena_img.height)
        assert bl1_map_alpha(bl1_arena_img) > 0.3, "the arena's walkable area filled"
        (bl1_bunker_img,) = bl1map.load_map(bl1_cooked, "arid_bunker")  # (gradient fills)
        assert bl1_bunker_img.width == 1504, bl1_bunker_img.width
        assert bl1map.load_map(bl1_cooked, "no_such_frame") == []
        # a DLC area's map: its anchor's DLCMap, a movie of its own (the Underdome lobby's: dlc2_maps.dlcmap_lobby)
        if (bl1_cooked / "DLC" / "DLC2").is_dir():
            (bl1_lobby_img,) = bl1map.load_map(bl1_cooked, "dlcmap1", "dlc2_maps.dlcmap_lobby")
            assert bl1_lobby_img.width > 100 and bl1_map_alpha(bl1_lobby_img) > 0.1, (bl1_lobby_img.width, bl1_lobby_img.height)
            assert bl1map.load_map(bl1_cooked, "dlcmap1", "nope_maps.dlcmap_nope") == []
        # the skill menu's branch names (Bl1Skills._read_branch_names): the "skills" clip's character frame's texts
        bl1_hunter = bl1map.clip_texts(bl1_cooked, "skills", "mordecai")
        assert bl1_hunter["tree1.text"] == "$<StringAliasMap:skills_hunter_branch1>" and bl1_hunter["tree3.text"].endswith("hunter_branch3>"), bl1_hunter
        assert bl1map.clip_texts(bl1_cooked, "skills", "roland")["tree2.text"].endswith("soldier_branch2>"), "no 'roland' label: the first frame"
        assert bl1map.clip_texts(bl1_cooked, "nope", "mordecai") == {}
        # its skill icons (Bl1Skills._read_skill_icons): the cell's clip in the character's frame, its "on" frame drawn
        # (the drawing only: what its "on" and "off" frames both show - not their state's tile, notched at the
        # bottom right: transparent corners then)
        bl1_icon_w, bl1_icon_h, bl1_icon_px = bl1map.clip_icon(bl1_cooked, "skills", "mordecai", "icon17", "on", "off")
        assert max(bl1_icon_w, bl1_icon_h) == bl1map.ICON_SIZE and any(bl1_icon_px[3::4]), (bl1_icon_w, bl1_icon_h)
        assert bl1_icon_px[3] == 0, "the top left corner: no tile"
        assert bl1map.clip_icon(bl1_cooked, "skills", "mordecai", "icon99", "on", "off") is None
        assert bl1map.clip_icon(bl1_cooked, "skills", "mordecai", "icon17", "nope", "off") is None
        from helios_tracker import gamework as bl1_work  # noqa: PLC0415
        bl1_icon_png = bl1_work.run_job(json.dumps({"fn": bl1_work.fn(bl1map.menu_icon_job), "cooked": str(bl1_cooked),
                                                    "parts": ["skills", "lilith", "icon24", "on", "off"]}))
        assert bl1_icon_png[:8] == b"\x89PNG\r\n\x1a\n", bl1_icon_png[:16]
        assert bl1map.MENU_ICON.fullmatch("menu.skills.mordecai.icon17.on.off") and not bl1map.MENU_ICON.fullmatch("menu.a.b")
        # its fonts: its font library's DefineFont3 (bl1fonts.py, swffont.py) - WillowBody, WillowHead, Brush Script Std
        from helios_tracker.games.bl1.files import bl1fonts  # noqa: PLC0415
        bl1_font_list = bl1fonts.catalogue(bl1_cooked)
        assert {"willowbody", "willowhead"} <= set(bl1_font_list) and bl1_font_list["willowbody"][5] == bl1_work.fn(bl1fonts.font_job), bl1_font_list
        bl1_body = bl1fonts.font(*bl1_font_list["willowbody"][2:5])
        bl1_glyph_a = next(g for g in bl1_body.glyphs if g.code == ord("A"))
        assert bl1_body.em == 1024 and len(bl1_body.glyphs) > 200 and len(bl1_glyph_a.contours) == 2 and bl1_glyph_a.advance > 0, (
            bl1_body.em, len(bl1_body.glyphs), bl1_glyph_a)
        bl1_body_ttf = bl1_work.run_job(json.dumps({"fn": bl1_font_list["willowbody"][5], "path": str(bl1_font_list["willowbody"][2]),
                                                    "idx": bl1_font_list["willowbody"][3], "n": bl1_font_list["willowbody"][4]}))
        assert bl1_body_ttf[:4] == b"\x00\x01\x00\x00" and b"glyf" in bl1_body_ttf[:400], bl1_body_ttf[:16]
        # its item card icons (games.Borderlands1.card_icon_png): the card movie's sprite holding a kind's keys - the
        # manufacturers' logos; the type's: the menus' item icon clip ("inicon": weapon types and items' ZippyFrame)
        bl1_brand_keys = ["anshin", "atlas", "corazza", "dahl", "eridan", "gearbox", "hyperion", "jakobs", "maliwan",
                          "pangolin", "s_and_s", "tediore", "torgue", "vladof"]
        bl1_logo_w, bl1_logo_h, bl1_logo_px = bl1map.card_icon(bl1_cooked, bl1_brand_keys, "jakobs")
        assert bl1_logo_w == bl1map.ICON_SIZE and bl1_logo_h < bl1_logo_w and any(bl1_logo_px[3::4]), (bl1_logo_w, bl1_logo_h)
        assert bl1map.item_icon(bl1_cooked, "sniper") and bl1map.item_icon(bl1_cooked, "shield") and bl1map.item_icon(bl1_cooked, "comm")
        assert bl1map.item_icon(bl1_cooked, "nope") is None
        # (its kind's square - placed with the first frame, "repeater", kept by the next ones - not drawn: only the
        # item's own drawing - the user)
        bl1_icons_movie = bl1map._menu_movie(bl1_cooked)
        bl1_icon_clip = next(c for tags in bl1_icons_movie.sprites.values() for code, body in tags if code == 26
                             for c, _m, n in [bl1map._place2(body)] if n and bl1map.ITEM_ICON.fullmatch(n))
        assert len(bl1_icons_movie.display_list(bl1_icon_clip, "sniper", carried=True)) == 2, "the square behind it too"
        assert len(bl1_icons_movie.display_list(bl1_icon_clip, "sniper")) == 1, "(its frame only places the rifle)"
        bl1_pistol_w, bl1_pistol_h, bl1_pistol_px = bl1map.item_icon(bl1_cooked, "repeater")
        assert bl1_pistol_px[3] == 0 and bl1_pistol_h < bl1_pistol_w, "the pistol without its square"
        assert bl1map.item_icon(bl1_cooked, "health"), "its cross: also what the empty frame after it shows"
        # its element icons: the card's "chemical" clip at the item's frame number (1: explosive, no level)
        assert bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, 1) and bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, 13)
        assert bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, 0) is None and bl1map.card_frame_icon(bl1_cooked, "nope", 1) is None
        assert bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire1") and bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire9") is None
        assert bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire3")[:2] == bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire0")[:2], (
            "a level's frame: its element's mark alone (moved a little: the number beside it), its number left out")
        assert bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire1")[:2] == bl1map.card_frame_icon(bl1_cooked, bl1map.ELEMENT_CLIP, "fire0")[:2], (
            "the first level too (its frame moves the mark: still the mark alone)")
        bl1_element_png = bl1_work.run_job(json.dumps({"fn": bl1_work.fn(bl1map.element_icon_job), "cooked": str(bl1_cooked), "clip": "chemical", "frame": 6}))
        assert bl1_element_png[:8] == b"\x89PNG\r\n\x1a\n", bl1_element_png[:16]
        bl1_item_png = bl1_work.run_job(json.dumps({"fn": bl1_work.fn(bl1map.item_icon_job), "cooked": str(bl1_cooked), "label": "repeater"}))
        assert bl1_item_png[:8] == b"\x89PNG\r\n\x1a\n", bl1_item_png[:16]
        assert bl1map.card_icon(bl1_cooked, bl1_brand_keys, "corazza") is None, "no logo of its own in the movie"
        assert bl1map.card_icon(bl1_cooked, ["nope"], "jakobs") is None
        # a pickup's icon (its PickupFlagIcon, as BL2's - probe_bl1_pickup_icons): its package found by name under CookedPC
        from helios_tracker.games.bl1.files import bl1textures  # noqa: PLC0415
        bl1_credits = bl1textures.texture_png(bl1_cooked, "FX_Items.Textures.Credits")
        assert bl1_credits and bl1_credits[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", bl1_credits[16:24]) == (128, 128), bl1_credits[:24]
        assert bl1textures.texture_png(bl1_cooked, "FX_Items.Textures.Nope") is None and bl1textures.texture_png(bl1_cooked, "Nope_Pkg.X") is None
        assert bl1textures.texture_png(bl1_cooked, "../x") is None
        bl1_work.stop()  # (its job started the worker: stopped, as the scan's)
        bl1_logo_png = bl1_work.run_job(json.dumps({"fn": bl1_work.fn(bl1map.card_icon_job), "cooked": str(bl1_cooked), "keys": bl1_brand_keys,
                                                    "label": "s_and_s"}))
        assert bl1_logo_png[:8] == b"\x89PNG\r\n\x1a\n", bl1_logo_png[:16]
        print(f"  BL1: packages (584), the arena's map anchor, its map rendered {bl1_arena_img.width} x {bl1_arena_img.height}")
    # Borderlands 1 Enhanced's files (project.json's bl1e): BL1's decoders as they are - its packages' version 594 read by
    # BL1's reader (an enum property's tag naming its enum: its HD textures), its menu movie's maps, its pickup icons
    bl1e_root = project.path("bl1e")
    if bl1e_root and (bl1e_cooked := bl1e_root / "WillowGame" / "CookedPC").is_dir():
        from helios_tracker.games.bl1.files import bl1map as bl1e_map, bl1textures as bl1e_textures  # noqa: PLC0415
        (bl1e_arena,) = bl1e_map.load_map(bl1e_cooked, "arid_arena")
        assert (bl1e_arena.width, bl1e_arena.height) == (463, 906), "its maps: the original's"
        bl1e_credits = bl1e_textures.texture_job(str(bl1e_cooked / "Packages" / "effects" / "FX_Items.upk"), "Textures.Credits")
        assert struct.unpack(">II", bl1e_credits[16:24]) == (2048, 2048), "its HD pickup icon (594's enum names read)"
        print(f"  BL1 Enhanced: packages (594), its map rendered {bl1e_arena.width} x {bl1e_arena.height}, its HD pickup icons")
    else:
        print("  BL1 Enhanced: not configured (project.json bl1e) - skipped")
    # A DLC map: its package is under DLC/<code name>/{Lic,Compat}/Content (gamedir.package_path)
    from helios_tracker import gamedir  # noqa: PLC0415
    real_cooked = gamedir.cooked_dir
    gamedir.cooked_dir = lambda: GAME_COOKED
    try:
        assert gamedir.package_path("Sanctuary_P.upk") == GAME_COOKED / "Sanctuary_P.upk" and gamedir.package_path("Nope_P.upk") is None
        # (the DLC's map: only if the install has it - its Lic/Content can be gone with the folder still there, 2026-10-04)
        if any((GAME_COOKED.parent.parent / "DLC" / "Sage").glob("*/Content/Sage_Underground_P.upk")):
            dlc = gamedir.package_path("Sage_Underground_P.upk")
            assert dlc is not None and "DLC" in dlc.parts, dlc
            t = time.perf_counter()
            (img,) = load_tactical_map(dlc, "Sage_UI_TacticalMap_Undergrnd.Undergrnd_P")
            assert (img.format, img.width, img.height) == ("PF_DXT5", 1024, 644), img
            print(f"  Sage_Underground_P (DLC): {img.name} {img.width}x{img.height} ({time.perf_counter() - t:.2f} s)")
        else:
            print("  Sage_Underground_P (DLC): not in this install - skipped")
    finally:
        gamedir.cooked_dir = real_cooked
    # The level challenge objects placed in a map's package (a co-op client's have no challenge / number - matched by
    # position: games.GAME.objects.discovered): Sanctuary's five Vault symbols, their numbers the host's
    # (_work/dev/tools/probes/probe_vault_discovered.txt, check_challenge_numbers.txt) - the first one's not written (its default, 1)
    from helios_tracker.games.bl2.files import challenges as placed_files  # noqa: PLC0415
    t = time.perf_counter()
    sanctuary_placed = json.loads(placed_files.placed_job([str(GAME_COOKED / "Sanctuary_P.upk")]))
    sanctuary_symbols = sorted((n, x, y, z) for x, y, z, n, chal in sanctuary_placed
                               if chal == "GD_Challenges.LevelChallenges.Sanctuary_VaultRoy")
    assert sanctuary_symbols == [(1, 6756, -3675, 2789), (2, 6537, -1675, 4338), (3, 11742, 5866, 3714), (4, 7874, 5470, 4276),
                                 (5, 3055, 3684, 3678)], sanctuary_placed
    print(f"  Sanctuary_P: {len(sanctuary_placed)} level challenge objects placed ({time.perf_counter() - t:.2f} s)")
    # A map drawn from a part of its texture (a GFx DefineSubImage, its image's id 0): the Pre-Sequel's ComFacility_P
    tps_cooked = project.path("tps")
    tps_facility = tps_cooked / "WillowGame" / "CookedPCConsole" / "ComFacility_P.upk" if tps_cooked else None
    if tps_facility is not None and tps_facility.is_file():
        (facility_img,) = load_tactical_map(tps_facility, "UI_TacticalMap_ComFacility.ComFacility_P")
        assert (facility_img.width, facility_img.height, facility_img.crop) == (1024, 1024, (0, 0, 743, 644)), facility_img
        print(f"  ComFacility_P (the Pre-Sequel): {facility_img.name} {facility_img.width}x{facility_img.height}, the part drawn"
              f" {facility_img.crop}")

    # A level load through the collector (fake world); the map is extracted on its thread
    ns = types.SimpleNamespace
    # A respawning player (_work/dev/tools/probes/probe_respawn.txt): hidden + awaiting a respawn -> their New-U spot
    spot = ns(X=19361.0, Y=-27830.0, Z=1581.0)
    # Down states (_work/dev/tools/probes/probe_respawn.txt): crippled / dead / fine
    injured = enum.Enum("EInjuredStage", ["INJURED_Not", "INJURED_Targeted"], start=0)
    dead_state = enum.Enum("EInjuredDeadState", ["INJUREDDEAD_None", "INJUREDDEAD_InitRagdoll"], start=0)
    down_state = col.Collector._down_state
    assert down_state(ns(InjuredState=injured.INJURED_Targeted, InjuredDeadState=dead_state.INJUREDDEAD_None)) == "crippled"
    assert down_state(ns(InjuredState=injured.INJURED_Targeted, InjuredDeadState=dead_state.INJUREDDEAD_InitRagdoll)) == "dead"
    assert down_state(ns(InjuredState=injured.INJURED_Not, InjuredDeadState=dead_state.INJUREDDEAD_None)) == ""
    assert down_state(ns()) == "", "no InjuredState: fine"
    # In a menu (_work/dev/tools/probes/probe_menu.txt): the player info's bGFxMenuOpen (any menu), the pawn's
    # bViewingStatusMenu (the status menu)
    in_menu = col.Collector._in_menu
    assert in_menu(ns(bViewingStatusMenu=False, PlayerReplicationInfo=ns(bGFxMenuOpen=1)))
    assert in_menu(ns(bViewingStatusMenu=True, PlayerReplicationInfo=ns(bGFxMenuOpen=0)))
    assert not in_menu(ns(bViewingStatusMenu=False, PlayerReplicationInfo=ns(bGFxMenuOpen=0)))
    assert not in_menu(ns()), "no such properties: not in a menu"
    # Opened containers: state 7 + no longer usable (host); a client gets the state only (_work/dev/tools/probes/probe_client_containers.txt)
    opened_box, closed_box = ns(SimpleAnimState=7, bCanBeUsed=(1, 0)), ns(SimpleAnimState=4, bCanBeUsed=(1, 0))
    looted = col.Collector._is_looted
    assert (looted(opened_box), looted(opened_box, True), looted(closed_box, True)) == (False, True, False)
    assert looted(ns(SimpleAnimState=7, bCanBeUsed=(0, 0))), "host: opened and no longer usable"
    respawn_state = col.Collector._respawn_state
    # Health / shield values for the page: the current truncated to a tenth (57.96 rounded to 58.0 showed 58, the game
    # 57), the max precise (sent on change)
    assert (col._vital(57.96), col._vital(107.89068603515625), col._vital(100.0)) == (57.9, 107.8, 100)
    assert (col._vital_max(107.89068603515625), col._vital_max(57.695556640625), col._vital_max(100.0)) == (107.8907, 57.6956, 100)
    # a player's oxygen (the Pre-Sequel's Oz meter - _work/dev/tools/probes/probe_tps2.txt): the pawn's OxygenPool, else their replicated one
    oxygen_pool = types.SimpleNamespace(Data=types.SimpleNamespace(CurrentValue=40.0, MaxValue=100.0))
    assert col.Collector._oxygen(types.SimpleNamespace(OxygenPool=oxygen_pool)) == (40.0, 100.0)
    assert col.Collector._oxygen(types.SimpleNamespace(OxygenPool=None, PlayerReplicationInfo=types.SimpleNamespace(OxygenPool=oxygen_pool))) \
        == (40.0, 100.0), "a co-op client's view: the replicated pool"
    assert col.Collector._oxygen(types.SimpleNamespace(PlayerReplicationInfo=None)) is None, "BL2: no oxygen"
    # an air dome's bubble (_work/dev/tools/probes/probe_dome_state.txt): its sphere's extent the radius, bAttached on / off
    def dome_io(extent: float, attached: bool) -> types.SimpleNamespace:
        return types.SimpleNamespace(CollisionComponent=types.SimpleNamespace(
            Bounds=types.SimpleNamespace(BoxExtent=types.SimpleNamespace(X=extent)), bAttached=attached))
    from helios_tracker import games as dome_games  # noqa: PLC0415
    dome_tps, dome_bl2 = dome_games.make_profile("TPS").objects, dome_games.make_profile("BL2").objects
    assert dome_tps.dome(dome_io(1687.2, True)) == [1687, 1] and dome_tps.dome(dome_io(976.0, False)) == [976, 0]
    assert dome_tps.dome(types.SimpleNamespace(CollisionComponent=None)) is None, "no sphere: no dome"
    # the Pre-Sequel's oxygen system's objects: its objects part's (BL2 has none - its objects not even tested by name)
    dome_def = lambda name: types.SimpleNamespace(Name=name)  # noqa: E731
    assert dome_tps.extra_fields(dome_io(1500.0, False), dome_def("IO_AirDome_Bubble_On")) == {"dome": [1500, 0]}
    assert dome_tps.extra_fields(dome_io(1500.0, False), dome_def("IO_AirDome_Generator_On")) == {"dg": 1}
    assert dome_tps.extra_fields(None, dome_def("IO_OxygenCracks_Large")) == {"o2": 1}
    assert dome_tps.extra_fields(None, dome_def("IO_FireBarrel")) == {}
    assert dome_bl2.extra_fields(dome_io(1500.0, False), dome_def("IO_AirDome_Bubble_On")) == {} and dome_bl2.dome(dome_io(1.0, True)) is None
    vacuum_state = enum.IntEnum("EVacuumState", ["VS_InAir", "VS_InVacuum"], start=0)
    assert col.Collector._in_vacuum(types.SimpleNamespace(VacuumComponent=types.SimpleNamespace(State=vacuum_state.VS_InVacuum)))
    assert not col.Collector._in_vacuum(types.SimpleNamespace(VacuumComponent=types.SimpleNamespace(State=vacuum_state.VS_InAir)))
    assert not col.Collector._in_vacuum(types.SimpleNamespace(VacuumComponent=None)), "BL2: never in a vacuum"
    # Skills (_work/dev/tools/probes/probe_passives.txt): the manager's running timed skills by player; the action skill
    # running / cooling down (its pool) / ready; timed passive effects; melee cooldown
    from helios_tracker.skills import SkillReader  # noqa: PLC0415

    skill_type = enum.Enum("ESkillType", ["SKILL_TYPE_Passive", "SKILL_TYPE_Action"], start=0)
    duration_type = enum.Enum("EEffectDurationType", ["DURATION_Infinite", "DURATION_Timed"], start=0)
    skill_state = enum.Enum("ESkillState", ["SKILL_Inactive", "SKILL_Active"], start=0)

    def skill_def(addr: int, name: str, kind, timed: bool = True):  # noqa: ANN001, ANN202
        return ns(_get_address=lambda: addr, SkillName=name, SkillType=kind,
                  DurationType=duration_type.DURATION_Timed if timed else duration_type.DURATION_Infinite)

    gunzerk = skill_def(0x901, "Gunzerking", skill_type.SKILL_TYPE_Action)
    buff = skill_def(0x902, "Locked and Loaded - active", skill_type.SKILL_TYPE_Passive)
    always = skill_def(0x903, "Quick Draw", skill_type.SKILL_TYPE_Passive, timed=False)
    player_pc = ns(_get_address=lambda: 0x950, SavedSkillTreeSkill=gunzerk, GetSkillCooldownTime=lambda: 42.0,
                   GetMeleeSkillCooldownTime=lambda: 15.0,
                   SkillCooldownPool=ns(Data=ns(CurrentValue=21.0, ConsumptionRate=2.0)),
                   MeleeSkillCooldownPool=ns(Data=ns(CurrentValue=0.0, ConsumptionRate=1.0)))

    def active(d, start: float, duration: float):  # noqa: ANN001, ANN202
        return ns(Definition=d, SkillState=skill_state.SKILL_Active, StartTime=start, Duration=duration, SkillInstigator=player_pc)

    manager = ns(ActiveSkills=[active(always, 0.0, 0.0), active(buff, 1630.0, 5.5)])
    player_pc.GetSkillManager = lambda: manager
    reader = SkillReader()
    reader.update(player_pc, 1631.0, 10.0)
    got = reader.player(ns(Controller=player_pc), 10.0)
    assert got == {"ak": ["c", 0.5, 10.5, "Gunzerking"], "ps": [["Locked and Loaded - active", 4.5, 5.5]]}, got
    manager.ActiveSkills.append(active(gunzerk, 1625.0, 20.0))  # the action skill running
    player_pc.SkillCooldownPool.Data.CurrentValue = 0.0
    player_pc.MeleeSkillCooldownPool.Data.CurrentValue = 7.5
    reader.update(player_pc, 1631.0, 10.5)
    got = reader.player(ns(Controller=player_pc), 10.5)
    assert got["ak"] == ["a", 0.7, 14.0, "Gunzerking"] and got["mk"] == [0.5, 7.5], got
    manager.ActiveSkills = []
    reader.update(player_pc, 1640.0, 11.0)
    assert reader.player(ns(Controller=player_pc), 11.0) == {"ak": ["r", "Gunzerking"], "mk": [0.5, 7.5]}
    assert reader.player(ns(Controller=None), 11.0) == {}, "no controller (co-op client)"
    driving = reader.player(ns(Controller=None, DrivenVehicle=ns(Controller=player_pc)), 11.0)
    assert driving == {"ak": ["r", "Gunzerking"], "mk": [0.5, 7.5]}, ("driving: the vehicle's controller", driving)
    # Another player, on the host (_work/dev/tools/probes/probe_action_skill.txt): no SavedSkillTreeSkill (the name: their
    # tree's action skill), their cooldown pool empty (the full cooldown from when their skill stopped
    # running - Phaselock's Duration said 120 s, it ended after 1 s)
    phaselock = skill_def(0x906, "Phaselock", skill_type.SKILL_TYPE_Action)
    other_pc = ns(_get_address=lambda: 0x960, SavedSkillTreeSkill=None, GetSkillCooldownTime=lambda: 13.0,
                  GetMeleeSkillCooldownTime=lambda: 0.0, PlayerSkillTree=ns(Skills=[ns(Definition=phaselock)]),
                  SkillCooldownPool=ns(Data=ns(CurrentValue=0.0, ConsumptionRate=1.0)))
    host = SkillReader()  # its own (the tests after this one go on with reader's clock)
    manager.ActiveSkills = [ns(Definition=phaselock, SkillState=skill_state.SKILL_Active, StartTime=2000.0,
                               Duration=120.0, SkillInstigator=other_pc)]
    host.update(player_pc, 2000.5, 12.0)
    assert host.player(ns(Controller=other_pc), 12.0)["ak"][::3] == ["a", "Phaselock"]
    manager.ActiveSkills = []
    host.update(player_pc, 2001.5, 13.0)  # stopped: last seen running at 2000.5
    got = host.player(ns(Controller=other_pc), 13.0)
    assert got == {"ak": ["c", 0.923, 12.0, "Phaselock"]}, ("another player's cooldown, computed", got)
    host.update(player_pc, 2014.0, 14.0)
    assert host.player(ns(Controller=other_pc), 14.0) == {"ak": ["r", "Phaselock"]}
    host.update(player_pc, 2005.0, 15.0)  # (still cooling at 2005, but:)
    host.update(player_pc, 3.0, 16.0)  # a level load: the world time restarted
    assert host.player(ns(Controller=other_pc), 16.0) == {"ak": ["r", "Phaselock"]}, "level load: not cooling"
    # not unlocked yet (the Pre-Sequel at Lv 1, _work/dev/tools/probes/probe_tps.txt): the tree's action skill at Grade 0 - its cooldown
    # reads a length, its pool empty: no "ak" (not "ready"); unlocked (Grade 1): ready
    cold_as_ice = skill_def(0x907, "Cold as Ice", skill_type.SKILL_TYPE_Action)
    locked_tree_skill = ns(Definition=cold_as_ice, Grade=0)
    locked_pc = ns(_get_address=lambda: 0x970, SavedSkillTreeSkill=cold_as_ice, GetSkillCooldownTime=lambda: 30.0,
                   GetMeleeSkillCooldownTime=lambda: 0.0, PlayerSkillTree=ns(Skills=[locked_tree_skill]),
                   SkillCooldownPool=ns(Data=ns(CurrentValue=0.0, ConsumptionRate=1.0)))
    locked_reader = SkillReader()
    locked_reader.update(locked_pc, 100.0, 20.0)
    assert locked_reader.player(ns(Controller=locked_pc), 20.0) == {}, "action skill not unlocked yet: nothing"
    locked_tree_skill.Grade = 1
    assert locked_reader.player(ns(Controller=locked_pc), 20.0 + 6.0) == {"ak": ["r", "Cold as Ice"]}, "unlocked: ready"
    # a nameless timed effect (an empty SkillName: three on a Pre-Sequel Lv 1 player): its object name, a guess ("raw" 1)
    nameless_skill = skill_def(0x908, "", skill_type.SKILL_TYPE_Passive)
    nameless_skill.Name = "Skill_LevelUp"
    nameless_skill._path_name = lambda: "GD_Test.Skills.Skill_LevelUp"
    manager.ActiveSkills = [ns(Definition=nameless_skill, SkillState=skill_state.SKILL_Active, StartTime=90.0, Duration=30.0,
                               SkillInstigator=locked_pc)]
    locked_pc.GetSkillManager = lambda: manager
    locked_reader.update(locked_pc, 100.0, 27.0)
    nameless_got = locked_reader.player(ns(Controller=locked_pc), 27.0)
    assert nameless_got["ps"] == [["Skill LevelUp", 20.0, 30.0, 1]], ("its object name, marked made up", nameless_got)
    manager.ActiveSkills = []
    # a hidden helper (Krieg's BloodOverdriveChild, dev text for a name, in no tree): shown as the tree
    # skill with its icon (_work/dev/tools/probes/probe_child_skill.txt)
    icon = ns(_path_name=lambda: "UI_Lilac_SharedSkillIcons_Psyc.SkillIcon-Psycho04")
    overdrive = skill_def(0x904, "Surcharge sanglante", skill_type.SKILL_TYPE_Passive, timed=False)
    overdrive.SkillIcon = icon
    child = skill_def(0x905, "Blood Overdrive Child - If you are reading this please bug it!", skill_type.SKILL_TYPE_Passive)
    child.SkillIcon = icon
    krieg_pc = ns(_get_address=lambda: 0x951, PlayerSkillTree=ns(Skills=[ns(Definition=overdrive)]))
    manager.ActiveSkills = [ns(Definition=child, SkillState=skill_state.SKILL_Active, StartTime=1640.0, Duration=8.0,
                               SkillInstigator=krieg_pc)]
    reader.update(player_pc, 1642.0, 12.0)
    assert reader._by_pc[0x951]["timed"] == [("Surcharge sanglante", 6.0, 8.0, False)], reader._by_pc
    assert respawn_state(ns(bHidden=True, bAwaitingInjuredRespawn=True, AwaitingRespawnResurrectLocation=spot)) == (True, spot)
    assert respawn_state(ns(bHidden=False, bAwaitingInjuredRespawn=True, AwaitingRespawnResurrectLocation=spot)) == (False, None)
    assert respawn_state(ns(bHidden=True, AwaitingRespawnResurrectLocation=spot)) == (False, None), "hidden alone"
    assert respawn_state(ns(bHidden=True, bIsAwaitingRespawn=True,
                            AwaitingRespawnResurrectLocation=ns(X=0.0, Y=0.0, Z=0.0))) == (True, None), "no spot"
    vol = ns(
        _path_name=lambda: "Sanctuary_P.TheWorld:PersistentLevel.WillowTacticalMapVolume_0",
        BrushComponent=ns(Bounds=ns(Origin=ns(X=-3072.0, Y=-10240.0, Z=4096.0), BoxExtent=ns(X=23552.0, Y=22528.0, Z=8192.0))),
        UnrealUnitsPerPixel=32.0,
        NorthOffsetInDegreesClockwise=0.0,
    )
    movie = ns(_path_name=lambda: "UI_TacticalMap_Sanctuary.Sanctuary_P")

    def pawn(addr: int, name: str, x: float, y: float, nxt: object = None, enemy: bool = False) -> object:
        return ns(
            _get_address=lambda: addr, Name=name, Class=ns(Name="WillowAIPawn", _get_address=lambda: 0xC100), bDeleteMe=False,
            bIsDead=False, bHidden=False,
            Location=ns(X=x, Y=y, Z=3690.0), Rotation=ns(Yaw=16384), GetMaxHealth=lambda: 100.0,
            GetHealth=lambda: 40.0, IsEnemy=lambda other: enemy, GetExpLevel=lambda: 12,
            GetShieldStrength=lambda: 25.0, GetMaxShieldStrength=lambda: 50.0 if enemy else 0.0,
            # the name: its balance's per-playthrough DisplayName (a property); the name functions
            # crashed the game - never called (they'd fail the check)
            BalanceDefinitionState=ns(BalanceDefinition=ns(PlayThroughs=[
                ns(PlayThrough=1, DisplayName=name.title()), ns(PlayThrough=2, DisplayName="Badass " + name.title())])),
            GetTargetName=lambda *a: (_ for _ in ()).throw(AssertionError("GetTargetName called on a pawn")),
            NextPawn=nxt, PlayerReplicationInfo=None,
        )

    # hidden (bHidden): not in the game's world - BL1's bus stop Claptrap, parked for a later scene: not shown
    hidden_npc = pawn(0x220, "claptrap", 9000.0, 3000.0)
    hidden_npc.bHidden = True
    seat = pawn(0x210, "seat", 10000.0, 3000.0, nxt=hidden_npc)  # a vehicle's turret seat: not shown
    seat.Class = ns(Name="WillowWeaponPawn", SuperField=None, _get_address=lambda: 0xC200)  # (seats: by class address)
    enemy = pawn(0x200, "bullymong", 10000.0, 3000.0, nxt=seat, enemy=True)
    me = pawn(0x100, "me", 10635.4, 5702.0, nxt=enemy)
    me.Class = ns(Name="WillowPlayerPawn", SuperField=None, _get_address=lambda: 0xC300)
    # Driving: the vehicle has taken the PlayerReplicationInfo (as seen in game)
    me.PlayerReplicationInfo = None
    me.DrivenVehicle = ns(PlayerReplicationInfo=ns(PlayerName="Zer0", ExpLevel=30, ExpPointsNextLevelAt=78861, CharacterNameIdDef=ns(
        Name="Assassin", LocalizedCharacterName="Zer0",
        CharacterClassId=ns(Name="Assassin", LocalizedClassNameNonCaps="Assassin"))))
    me.HealthVar, me.HealthMaxVar, me.ShieldVar, me.ShieldMaxVar = 141.0, 999.0, 60, 999  # (wrong while driving)
    # Driving: the functions, not the properties (seen: max health = health in a vehicle)
    me.GetHealth, me.GetMaxHealth = (lambda: 141.0), (lambda: 141.0)
    me.GetShieldStrength, me.GetMaxShieldStrength = (lambda: 60.0), (lambda: 120.0)
    def struct(**values: object) -> object:  # a WrappedStruct stand-in: _type._fields() + _get_field
        kinds = {int: "IntProperty"}
        fields = [ns(Name=k, Class=ns(Name=kinds.get(type(v), "ObjectProperty"))) for k, v in values.items()]
        return ns(_type=ns(_fields=lambda: iter(fields)), _get_field=lambda f: values[f.Name])

    weapon_data = struct(
        WeaponTypeDefinition=ns(Name="WT_SMG_Hyperion", Outer=ns(Name="A_Weapons"), Typename="Sub-Machine Gun"),
        ManufacturerDefinition=ns(Name="Hyperion", Outer=ns(Name="Manufacturers"),
                                  Grades=[ns(DisplayName="Hyperion"), ns(DisplayName="Hyperion+")]),
        ManufacturerGradeIndex=1,
        BarrelPartDefinition=ns(Name="SMG_Barrel_Hyperion", Outer=ns(Name="Barrel")),
        TitlePartDefinition=ns(Name="Title_Barrel_Hyperion", Outer=ns(Name="Title_Hyperion"), PartName="Bitch"),
    )
    serial_state = enum.IntEnum("SerialNumberState", ["SNS_Empty", "SNS_Encrypted", "SNS_Full"], start=0)
    weapon = ns(
        _get_address=lambda: 0x300, Class=ns(Name="WillowWeapon", SuperField=None), Inventory=None,
        GetShortHumanReadableName=lambda: "Unkempt Harold", RarityLevel=5, ExpLevel=30, MonetaryValue=4321,
        InstantHitDamage=512.4, ProjectilesPerShot=3.0, FireInterval=0.25, ClipSize=16.0, ReloadTime=2.25,
        QuickSelectSlot=1, DefinitionData=weapon_data,
        # its serial: a BL2 Law's (_work/dev/tools/probes/probe_serial2.txt: the packed bits, unique id 235059291, no check yet)
        CreateSerialNumber=lambda: ns(State=serial_state.SNS_Full, RunningCounter=309, Buffer=tuple(bytes.fromhex(
            "875bb8020effff008747024006814042c38885110d2301c6ffffffffd230feff4fc38840820de3ff"))),
    )
    shield = ns(
        _get_address=lambda: 0x301, Class=ns(Name="WillowShield", SuperField=None), Inventory=None,
        GetShortHumanReadableName=lambda: "Adaptive Shield", RarityLevel=2, ExpLevel=28, MonetaryValue=900,
        DefinitionData=None, GetZippyFrame=lambda: "Shield", ElementalFrame="None",  # (its card's type frame)
    )
    me.InvManager = ns(InventoryChain=weapon, ItemChain=None, Backpack=[shield])
    skill_def = ns(_get_address=lambda: 0x401, Name="Headsh0t", SkillName="Headsh0t", MaxGrade=5,
                   SkillDescription="[skill]Critical Hit[-skill] damage")
    branch = ns(  # the static layout: tier 1 = [skill, empty, empty]
        _get_address=lambda: 0x400, Name="Branch_Sniping", BranchName="Sniping",
        # (a hidden helper after the real skill, as Krieg's trees have: not in the grid)
        Tiers=[ns(Skills=[skill_def, ns(_get_address=lambda: 0x402, Name="_Helper")], PointsToUnlockNextTier=5)],
        Layout=ns(Tiers=[ns(bCellIsOccupied=[True, False, False])]),
    )
    skill = skill_def
    me.Controller = ns(
        _get_address=lambda: 0x110,
        ExpPool=ns(Data=ns(CurrentValue=77851.0)), GetExpPointsRequiredForLevel=lambda level: 70000,
        PlayerClass=ns(Name="CharClass_Assassin"),
        PlayerSkillTree=ns(  # as the game has it: PlayerSkillTree{Branch,Tier,Skill}Data, linked by index
            Branches=[ns(Definition=branch, TierIndices=[0], ParentBranchIndex=3)],  # a child of the root
            Tiers=[ns(TierNumber=1, ParentBranchIndex=0, SkillIndices=[0], bUnlocked=True)],
            Skills=[ns(Definition=skill, Grade=4, ParentTierIndex=0)],
            GetSkillPointsSpentInTree=lambda: 4,
        ),
    )
    # the world's levels (collector._levels): the persistent one (the world info's Outer) and a streamed one's
    world_level = ns(Class=ns(Name="Level"), _get_address=lambda: 0x9000)
    streamed_level = ns(Class=ns(Name="Level"), _get_address=lambda: 0x9001)
    wi = ns(
        GetStreamingPersistentMapName=lambda: "Sanctuary_P",
        GetMapInfo=lambda: ns(TacticalMapVolume=vol, TacticalMapMovie=movie),
        PawnList=me,
        Outer=world_level,
        StreamingLevels=[None, ns(LoadedLevel=streamed_level), ns(LoadedLevel=None)],
    )
    col.ENGINE = ns(GetCurrentWorldInfo=lambda: wi)
    col.get_pc = lambda **k: ns(MyWillowPawn=me, Rotation=ns(Yaw=0))
    gamedir.cooked_dir = lambda: GAME_COOKED
    barrel = ns(  # an interactive object whose display name comes from its balance definition
        Name="WillowInteractiveObject_3", Outer=world_level, bDeleteMe=False, bHidden=False,
        Location=ns(X=9000.0, Y=1000.0, Z=3690.0), InteractiveObjectDefinition=ns(Name="IO_FireBarrel"),
        BalanceDefinitionState=ns(BalanceDefinition=ns(DefaultDisplayName="Incendiary Barrel")),
        Class=ns(Name="WillowInteractiveObject"), _get_address=lambda: 0x500,
        GetTargetName=lambda: "", GetHumanReadableName=lambda: "",
    )
    # The mission tracker (as seen in game, _work/dev/tools/probes/probe_missions.txt): one tracked mission with an
    # active area objective and an inactive one, plus an active quest giver on an NPC
    # The mission log (_work/dev/tools/probes/probe_quests.txt): MissionList entries {MissionDef, Status,
    # ObjectivesProgress (per ObjectiveDefs entry), ActiveObjectiveSet}; a done story mission, the
    # tracked one (3 objectives, the current step = the last two), a side mission it unlocked
    # (available) and one needing the tracked mission (locked)
    status = enum.Enum("EMissionStatus", ["MS_NotStarted", "MS_Active", "MS_Complete"], start=0)
    secure = ns(Name="Securethetown", ProgressMessage="Sécuriser la ville", ObjectiveCount=1, bRememberItemsWithinObjective=False,
                _get_address=lambda: 0x650)
    kill = ns(Name="KillBandits", ProgressMessage="Tuer des bandits", ObjectiveCount=5, bRememberItemsWithinObjective=False,
              _get_address=lambda: 0x651)
    # (its station: set below, once the stations exist)
    extra = ns(Name="Bonus", ProgressMessage="Bonus", ObjectiveCount=1, bObjectiveIsOptional=True, bRememberItemsWithinObjective=False,
               _get_address=lambda: 0x652)

    # travel stations (_work/dev/tools/probes/probe_area.txt): the name the game shows, the map they're in
    shelf = ns(_get_address=lambda: 0x680, StationDisplayName="Southern Shelf", StationLevelName="SouthernShelf_P")
    sanctuary = ns(_get_address=lambda: 0x681, StationDisplayName="Sanctuary", StationLevelName="Sanctuary_P")
    bay = ns(_get_address=lambda: 0x682, StationDisplayName="Southern Shelf - Bay", StationLevelName="SouthernShelf_P")

    def mission_def(addr: int, path: str, name: str, number: int, plot: bool, deps: list, objectives: list = ()) -> object:
        return ns(_get_address=lambda: addr, _path_name=lambda: path, Name=path.split(".")[-1], MissionName=name,
                  MissionNumber=number, bPlotCritical=plot, Dependencies=deps, ObjectiveDefs=list(objectives),
                  MissionDescription="[place]Liar's Berg[-place] needs you.", MissionGiver="Claptrap", GameStage=3,
                  TravelStation=shelf if number < 20 else None, TurnInStation=sanctuary if number == 2 else None)

    kill.StationOverride = bay  # where that step is done (MissionObjectiveDefinition.StationOverride)
    henchman = mission_def(0x610, "GD_Episode02.M_Ep2_Henchman", "Aveugle", 1, True, [])
    mission = mission_def(0x600, "GD_Episode02.M_Ep2a_MoreGuns", "Ménage à Liar's Berg", 2, True, [henchman], [secure, kill, extra])
    mission.bGameStageLocked = True  # picked up: its level is set (GameStage 3 from mission_def)
    side = mission_def(0x620, "GD_Z1_Side.M_Side", "Side job", 20, False, [henchman])
    later = mission_def(0x630, "GD_Z1_Later.M_Later", "Later job", 21, False, [mission])
    log_entries = [
        ns(MissionDef=henchman, Status=status.MS_Complete, ObjectivesProgress=[]),
        ns(MissionDef=mission, Status=status.MS_Active, ObjectivesProgress=[1, 3, 0],
           ActiveObjectiveSet=ns(ObjectiveDefinitions=[kill, extra]), SubObjectiveSets=[]),
        ns(MissionDef=side, Status=status.MS_NotStarted, ObjectivesProgress=[], bHeardKickoff=True),
        ns(MissionDef=later, Status=status.MS_NotStarted, ObjectivesProgress=[]),
    ]
    area = ns(Location=ns(X=28354.0, Y=-12060.0, Z=3310.0), AreaRadius=2125)

    def waypoint(addr: int, owner: object, active: bool, objective: object = None, cls: str = "MissionObjectiveWaypointComponent") -> object:
        return ns(_get_address=lambda: addr, Class=ns(Name=cls), bActive=active, Owner=owner,
                  WaypointInfo=ns(LinkedObjective=objective))

    tracker = ns(Name="MissionTracker_0", ActiveMission=mission, MissionList=log_entries, MissionWaypoints=[ns(Mission=mission, Waypoints=[
        waypoint(0x700, area, True, secure),
        waypoint(0x701, ns(Location=ns(X=1.0, Y=2.0, Z=3.0), AreaRadius=0), False, ns(Name="MeetBrewster", ProgressMessage="x")),
        waypoint(0x702, ns(_get_address=lambda: 0x703, Location=ns(X=5.0, Y=6.0, Z=7.0)), True, cls="MissionDirectiveWaypointComponent"),
    ])])
    real_find_all = col.unrealsdk.find_all
    # the level's discovery areas (_work/dev/tools/probes/probe_discovery.txt): a named one, a fog of war only one
    def discovery(n, short, name, fog, r):
        return ns(Name=f"WorldDiscoveryArea_{n}", Outer=streamed_level, bDeleteMe=False, bUseCustomName=False,
                  CustomName="None", DefaultWorldAreaShortName=short, WorldAreaDisplayName=name, bForFogOfWarOnly=fog,
                  DetectionRadius=r, Location=ns(X=100.4, Y=-200.0, Z=30.0))
    areas_fake = [discovery(4, "SOUTHERNSHELF_PWDA_4", "Wreck Of The Ice Sickle", False, 4644.0),
                  discovery(3, "SOUTHERNSHELF_PWDA_3", "", True, 5908.1)]
    # another map's persistent level loaded outside the world (Loot Midget World's level merges: tundraexpress_p in Three
    # Horns - Divide): its actors skipped - a function called on one crashed the game (GetTargetName); the objects
    # check below expects the barrel alone
    def merged_crash(*_a):
        raise AssertionError("a game function called on an actor of a level outside the world")
    merged_level = ns(Class=ns(Name="Level"), _get_address=lambda: 0x9002)
    merged_io = ns(**{**vars(barrel), "Name": "WillowInteractiveObject_19", "_get_address": lambda: 0x5E0,
                      "Outer": merged_level, "BalanceDefinitionState": None, "GetTargetName": merged_crash,
                      "GetHumanReadableName": merged_crash})
    merged_area = ns(**{**vars(discovery(9, "TUNDRAEXPRESS_PWDA_9", "Tundra Express Farmstead", False, 3000.0)),
                        "Outer": merged_level})
    col.unrealsdk.find_all = lambda cls, exact=True: {"WillowInteractiveObject": [barrel, merged_io], "MissionTracker": [tracker],
                                                     "WorldDiscoveryArea": [*areas_fake, merged_area]}.get(cls, [])
    hub = Hub()
    c = col.Collector(hub)
    c.tick(1000.0)
    assert "state" not in hub._channels, "collected with no page connected"
    hub.clients = 1  # a page is open
    c.tick(1001.0)
    c.tick(1001.1)  # one heavy task per tick: pickups, then objects, the level's lookups (tracker, areas), then players
    for lookup_at in (1001.2, 1001.3, 1001.4):
        c.tick(lookup_at)
    # the players' cards: a few ms a pass (inspector.ITEMS_SECONDS) - the passes go on until they're all built (its
    # first one published as it is: the pane at once)
    from helios_tracker.inspector import players_complete as collector_players_complete  # noqa: PLC0415
    for _players_pass in range(30):  # (the pass itself, again: the ticks' clock left as the checks below expect it)
        if collector_players_complete():
            break
        c._publish_players()
    level: dict = {}
    for _ in range(100):
        level = json.loads(hub.latest("level"))
        if level["status"] != "loading":
            break
        time.sleep(0.05)
    assert level["status"] == "ready" and level["upp"] == 128.0 and level["center"] == [-3072.0, -10240.0], level
    # the game and its features, for the page (games.py -> game.js)
    assert level["game"] == "bl2" and level["features"] == ["challenges", "damage", "discovery", "slag", "travelhints"], (level.get("game"), level.get("features"))
    # the level message's features are the session's (profiles.md): the Damage Log switched off - sent again without it,
    # the same level (the page resets nothing); back on
    c.set_feature("damage", False)
    level_off = json.loads(hub.latest("level"))
    assert level_off["features"] == ["challenges", "discovery", "slag", "travelhints"] and level_off["id"] == level["id"], level_off["features"]
    assert not c.damage.enabled, "off: the log's hooks out, its history dropped"
    c.set_feature("damage", True)
    assert json.loads(hub.latest("level"))["features"] == level["features"] and c.damage.enabled
    # The games' profiles (games.py): one per game, by mods_base's name; each other game only what differs from BL2
    from helios_tracker import games as game_profiles  # noqa: PLC0415
    profile_bl2, profile_tps, profile_bl1 = (game_profiles.make_profile(n) for n in ("BL2", "TPS", "BL1"))
    assert type(game_profiles.GAME) is type(profile_bl2), "the fake mods_base's game: BL2"
    # (the damage log: the Pre-Sequel's too - BL2's part, on the user's word; no slag there: its Cryo a damage over time)
    assert profile_tps.features == (profile_bl2.features | {"oxygen", "jumppads"}) - {"slag", "travelhints"} and profile_tps.packages == "CookedPCConsole"
    assert profile_bl1.features == set() and profile_bl1.packages == "CookedPC" and profile_bl1.gibbed_prefix == ""
    # another player on a co-op client: no controller (not replicated) - no skills, the reason the page shows; it raised in
    # BL1 (its PlayerClass), the player dropped from the list and "Who" (the map showed both pawns)
    bl1_other = {"local": False}
    profile_bl1.skills.read(None, bl1_other, {})
    assert bl1_other == {"local": False, "skillsWhy": "coopClient"}, bl1_other
    # another player's on the host: their controller's ranks are the game's misplaced copy - not shown
    bl1_hosted = {"local": False}
    profile_bl1.skills.read(ns(PlayerSkills=[], SkillTreeBranches=[]), bl1_hosted, {})
    assert bl1_hosted == {"local": False, "skillsWhy": "unavailable"}, bl1_hosted
    # their gear: the gun in their hands is their pawn's AttachedWeapon (Weapon None; _work/dev/tools/probes/probe_bl1_other_gear.txt)
    bl1_sniper = ns(Name="WillowWeapon_25")
    assert profile_bl1.pawns.shown_gear(ns(AttachedWeapon=bl1_sniper, Weapon=None, EquippedItems=[None] * 3)) == [bl1_sniper, None, None, None]
    # their missions: no MissionTracker on a BL1 co-op client (_work/dev/tools/probes/probe_bl1_client_missions.txt) - its log the
    # controller's anyway: readable without one (BL2's: the tracker's), the tracked one the controller's playthrough entry's
    assert not profile_bl2.missions.readable(None) and profile_bl1.missions.readable(None)
    bl1_mb = sys.modules["mods_base"]
    bl1_real_pc, bl1_real_engine = bl1_mb.get_pc, bl1_mb.ENGINE
    bl1_active = ns(Name="M_HarvestCrystals_Electrical")
    bl1_mb.get_pc = lambda **k: ns(MissionPlaythroughData=[ns(ActiveMission=bl1_active), ns(ActiveMission=None)])
    bl1_mb.ENGINE = ns(GetCurrentWorldInfo=lambda: ns(GRI=ns(HostCurrentPlaythrough=0)))
    try:
        assert profile_bl1.missions.active(None) is bl1_active
        assert profile_bl1.missions.active(ns(ActiveMission=None)) is None, "a tracker (the host): its own"
    finally:
        bl1_mb.get_pc, bl1_mb.ENGINE = bl1_real_pc, bl1_real_engine
    assert (profile_bl2.exe_depth, profile_bl1.exe_depth) == (2, 1), "Binaries/Win32/Borderlands2.exe, Binaries/Borderlands.exe"
    # BL1's world is "Loader" in every area: the area is its first LevelStreamingPersistent (_work/dev/tools/probes/probe_bl1.txt);
    # none (the main menu): the world's own package
    profile_wi = ns(GetStreamingPersistentMapName=lambda: "Sanctuary_P", _path_name=lambda: "Loader.TheWorld:PersistentLevel.WorldInfo_1",
                    StreamingLevels=[ns(Class=ns(Name="LevelStreamingPersistent"), PackageName="arid_p"),
                                     ns(Class=ns(Name="LevelStreamingKismet"), PackageName="arid_env")])
    assert profile_bl2.world.map_name(profile_wi) == "Sanctuary_P" and profile_bl1.world.map_name(profile_wi) == "arid_p"
    profile_menu = ns(_path_name=lambda: "menumap.TheWorld:PersistentLevel.WorldInfo_0", StreamingLevels=[])
    assert profile_bl1.world.map_name(profile_menu) == "menumap" and profile_bl1.world.level_key(profile_menu, "menumap") == ("menumap",)
    # BL1's pause: the escape menu's Pauser, or a status menu's bStatusMenuOnly (inventory, map, skills); its equipped
    # items' kind from their definition's slot (one class for them all)
    import enum  # noqa: PLC0415
    assert profile_bl1.world.paused(ns(Pauser=None, bStatusMenuOnly=True)) and not profile_bl1.world.paused(ns(Pauser=None, bStatusMenuOnly=False))
    assert profile_bl2.world.paused(ns(Pauser=object())) and not profile_bl2.world.paused(ns(Pauser=None, bStatusMenuOnly=True))
    bl1_slot = enum.IntEnum("EEquipmentLoc", ["EQUIPLOC_Shield", "EQUIPLOC_MOD", "EQUIPLOC_Deck"], start=0)
    bl1_shield = ns(Class=ns(Name="WillowEquipAbleItem", SuperField=None),
                    DefinitionData=ns(ItemDefinition=ns(EquipmentLocation=bl1_slot.EQUIPLOC_Shield)))
    assert profile_bl1.items.kind(bl1_shield) == "shield" and profile_bl2.items.kind(bl1_shield) == "item"
    assert profile_bl1.items.kind(ns(Class=ns(Name="WillowWeapon", SuperField=None))) == "weapon", "the class first"
    # BL1's object behaviours: its behaviour sets' event arrays and reactions (its barrels' Behavior_Explode is there)
    bl1_explode = ns(Class=ns(Name="Behavior_Explode"))
    bl1_barrel = ns(DefaultBehaviorSet=ns(OnSpawn=[], OnBehaviorSetEnabled=[], OnBehaviorSetDisabled=[], OnTouch=[], OnUnTouch=[],
                                         OnUsedBy=[], OnTakeDamage=[None], OnKilled=[], TimerEvents=[], CounterEvents=[],
                                         CustomEvents=[ns(Behaviors=[bl1_explode])]),
                    ExtraBehaviorSets=[])
    assert profile_bl1.objects.behaviors(bl1_barrel) == [bl1_explode]
    # BL1's vending machines: their own class (no WillowVendingMachineBase), no shop titles in its menu
    from helios_tracker import shops as profile_shops  # noqa: PLC0415
    bl1_machine = ns(Class=ns(Name="WillowVendingMachine", SuperField=ns(Name="WillowInteractiveObject", SuperField=None)))
    assert not profile_shops.is_machine(bl1_machine), "BL2's profile: not its machine class"
    real_profile = game_profiles.GAME
    game_profiles.GAME = profile_bl1
    try:
        assert profile_shops.is_machine(bl1_machine), "BL1's profile: its machines' own class"
    finally:
        game_profiles.GAME = real_profile
    assert profile_bl1.vending_titles is None and profile_bl2.vending_titles == "VendingMachineExGFxMovie"
    # the updater's one-shot reload: a function each game calls every frame (BL1's viewport client has no Tick)
    assert (profile_bl2.tick_function, profile_bl1.tick_function) == ("WillowGame.WillowGameViewportClient:Tick", "Engine.GameViewportClient:Tick")
    # the price: BL2's call (item, controller, quantity), BL1's (item, quantity) - no controller
    priced = ns(GetSellingPriceForInventory=lambda *a: 1000 + len(a))
    assert (profile_bl2.shops.selling_price(priced, "item", "pc"), profile_bl1.shops.selling_price(priced, "item", "pc")) == (1003, 1002)
    # its prices' currency: BL2's machine says (FormOfCurrency), BL1's has none - dollars
    assert profile_bl1.shops.currency(ns()) == "CURRENCY_Credits"
    assert profile_bl2.ui_stat_kinds == {"shield"} and profile_bl1.ui_stat_kinds == {"shield", "grenade", "classmod"}
    # card stat decimals: BL2's presentation says (FloatPrecision), BL1's has none - one (its SG330's accuracy 6.7)
    assert (profile_bl2.items.presented_decimals(ns(FloatPrecision=2)), profile_bl1.items.presented_decimals(ns())) == (2, 1)
    # the shops' timer: BL2's host count (a client: the replicated one), BL1's replicated one (what its menu shows)
    timer_host, timer_gri = ns(SecondsUntilShopsReset=922.85), ns(SecondsUntilShopsReset=925)
    assert profile_bl2.shops.timer_source(ns(Game=timer_host, GRI=timer_gri)) is timer_host
    assert profile_bl2.shops.timer_source(ns(Game=None, GRI=timer_gri)) is timer_gri
    assert profile_bl1.shops.timer_source(ns(Game=timer_host, GRI=timer_gri)) is timer_gri
    # BL1's card lines (_work/dev/tools/probes/probe_bl1_cards.txt, an SG330): the modifier, remapped / its sign flipped / x 100 /
    # rounded as its presentation says - the game's "4.0x", "+43%", "+1"; BL2's: the page's own (None)
    line_rounding = enum.IntEnum("EAttributePresentationRoundingMode", ["ATTRROUNDING_Float", "ATTRROUNDING_IntRound", "ATTRROUNDING_IntCeil",
                                                                         "ATTRROUNDING_IntFloor"], start=0)

    def bl1_pres(**flags: object) -> types.SimpleNamespace:
        return ns(**{"bValueRemappingEnabled": False, "bDisplayAsInverse": False, "bDisplayAsPercentage": False,
                     "RoundingMode": line_rounding.ATTRROUNDING_Float, **flags})
    zoom_pres = bl1_pres(bValueRemappingEnabled=True, bDisplayAsInverse=True, RemappingData=ns(
        InputValueMn=ns(BaseValueConstant=-100.0, BaseValueAttribute=None, InitializationDefinition=None, BaseValueScaleConstant=1.0),
        InputValueMx=ns(BaseValueConstant=0.0, BaseValueAttribute=None, InitializationDefinition=None, BaseValueScaleConstant=1.0),
        OutputValueMn=ns(BaseValueConstant=-10.0, BaseValueAttribute=None, InitializationDefinition=None, BaseValueScaleConstant=1.0),
        OutputValueMx=ns(BaseValueConstant=0.0, BaseValueAttribute=None, InitializationDefinition=None, BaseValueScaleConstant=1.0)))
    card_shown = [profile_bl1.items.card_line_value(ns(ModifierValue=-40.0), zoom_pres, ns()),
                  profile_bl1.items.card_line_value(ns(ModifierValue=-0.4318), bl1_pres(bDisplayAsInverse=True, bDisplayAsPercentage=True), ns()),
                  profile_bl1.items.card_line_value(ns(ModifierValue=1.0), bl1_pres(RoundingMode=line_rounding.ATTRROUNDING_IntFloor), ns()),
                  profile_bl1.items.card_line_value(ns(ModifierValue=0.0673), bl1_pres(bDisplayAsPercentage=True, RoundingMode=line_rounding.ATTRROUNDING_IntCeil), ns())]
    assert card_shown == [(4.0, 1), (43.0, 0), (1.0, 0), (7.0, 0)], card_shown
    assert profile_bl2.items.card_line_value(ns(ModifierValue=1.0), bl1_pres(), ns()) is None
    # weapon card damage rounding: BL1's presentation rounds up (85.2 -> 86), BL2's a whole number, rounded
    assert profile_bl1.damage_presentation.endswith("AttrPresent_WeaponDamage") and profile_bl2.damage_presentation is None
    damage_rounding = enum.IntEnum("EAttributePresentationRoundingMode", ["ATTRROUNDING_Float", "ATTRROUNDING_IntCeil"], start=0)
    assert sys.modules["helios_tracker.inspector"]._presented(ns(RoundingMode=damage_rounding.ATTRROUNDING_IntCeil), 85.2) == (86, 0)
    # a game text's HTML entities decoded (BL1's manufacturer "S&amp;S Munitions": the page escaped it again)
    assert sys.modules["helios_tracker.inspector"]._localized(ns(Grades=[ns(DisplayName="S&amp;S Munitions")]), 0) == "S&S Munitions"
    # BL1's rarity table: its RarityLevelColors entries' level ranges (no index function) - 12 rare blue, 18 epic purple
    bl1_rarity = profile_bl1.items.rarity_table(ns(RarityLevelColors=[
        ns(MinLevel=-1, MaxLevel=1, Color=ns(R=255, G=255, B=255)), ns(MinLevel=2, MaxLevel=4, Color=ns(R=255, G=255, B=255)),
        ns(MinLevel=5, MaxLevel=10, Color=ns(R=61, G=210, B=11)), ns(MinLevel=11, MaxLevel=15, Color=ns(R=47, G=120, B=255)),
        ns(MinLevel=16, MaxLevel=49, Color=ns(R=145, G=50, B=200))]))
    assert bl1_rarity["12"] == [3, "#2f78ff"] and bl1_rarity["18"] == [4, "#9132c8"] and bl1_rarity["0"][0] == 0 and "-1" not in bl1_rarity, bl1_rarity
    assert profile_bl2.shops.currency(ns(FormOfCurrency=enum.IntEnum("ECurrencyType", ["CURRENCY_Credits", "CURRENCY_Eridium"], start=0).CURRENCY_Eridium)) == "CURRENCY_Eridium"
    # BL1's skills (_work/dev/tools/probes/probe_bl1_skills.txt): its action skill locked at Grade 0 (PlayerSkills[ActionSkillPlayerSkillIndex]);
    # its tree from SkillTreeBranches' tiers - indices into PlayerSkills (-1: an empty cell), the points a tier asks from
    # the class's PlayerSkillSet, the First branch (the action skill alone) the root
    branch_enum = enum.IntEnum("ESkillBranch", ["SKILLBRANCH_None", "SKILLBRANCH_First", "SKILLBRANCH_Left"], start=0)
    bloodwing = ns(_get_address=lambda: 0x5B1, Name="A_LaunchBloodwing", SkillName="Bloodwing", MaxGrade=1, SkillDescription="")
    focus = ns(_get_address=lambda: 0x5B2, Name="Focus", SkillName="Focus", MaxGrade=5, SkillDescription="Increases accuracy")
    bl1_skills = [ns(Definition=ns(_get_address=lambda: 0x5B0, Name="Fire", SkillName="Fire", MaxGrade=12, SkillDescription=""), Grade=0),
                  ns(Definition=bloodwing, Grade=0), ns(Definition=focus, Grade=2)]
    bl1_ctrl = ns(_get_address=lambda: 0x5C0, PlayerSkills=bl1_skills, ActionSkillPlayerSkillIndex=1, SkillTreeBranches=[
        ns(BranchIndex=branch_enum.SKILLBRANCH_First, PointsSpentInBranch=0, Tiers=[ns(TierIndex=0, PlayerSkillIndexList=[-1, 1])]),
        ns(BranchIndex=branch_enum.SKILLBRANCH_Left, PointsSpentInBranch=2, Tiers=[ns(TierIndex=0, PlayerSkillIndexList=[2, -1])])],
        PlayerClass=ns(PlayerSkillSet=ns(FirstBranch=ns(Tiers=[ns(PointsToUnlockNextTier=1)]),
                                         LeftBranch=ns(Tiers=[ns(PointsToUnlockNextTier=5)]))))
    assert profile_bl1.skills.action_locked(bl1_ctrl), "Bloodwing at Grade 0: locked"
    # BL1's item cards show the level the item needs (probe_bl1_levels: ExpLevel 6, its card 4), BL2's its level
    bl1_gun = ns(GetControllerPlayerExpLevelRequiredToUse=lambda c: 4)
    assert profile_bl1.items.zippy_frame(ns(ZippyFrame="shield")) == "shield", "BL1's card type frame: a property"
    # BL1's mission items: usable items whose definition says bMissionItem (no WillowMissionItem class) - "Power Coupling"
    bl1_coupling = ns(Class=ns(Name="WillowUsableItem"), DefinitionData=ns(ItemDefinition=ns(
        _get_address=lambda: 0x7C1, bMissionItem=True, Presentation=ns(Name="MissionObject"))))
    assert profile_bl1.items.pickup_kind(bl1_coupling) == "mission", profile_bl1.items.pickup_kind(bl1_coupling)
    assert profile_bl2.items.pickup_kind(bl1_coupling) == "", "BL2's: its presentation (no bMissionItem rule)"
    # its card element: an item's frame number (FlashTechFrame - probe_bl1_elements: an Explosive MIRV's 1.0), 0 none
    assert profile_bl1.items.element_frame(ns(GetTechIconFrame=lambda: 1.0), "grenade") == "1"
    assert profile_bl1.items.element_frame(ns(GetTechIconFrame=lambda: 0.0), "shield") == ""
    # a weapon's: its damage type's element and its tech level (probe_bl1_elements: The Clipper, "fire1" - its card's x1)
    bl1_dmg_enum = enum.IntEnum("EDamageType", ["DAMAGE_TYPE_Unknown", "DAMAGE_TYPE_Incindiary", "DAMAGE_TYPE_Shock"], start=0)
    bl1_clipper = ns(DefinitionData="data", StaticCalculateWeaponTechLevelForUI=lambda d: (1, d),
                     StaticGetWeaponDamageType=lambda d: (ns(DamageType=bl1_dmg_enum.DAMAGE_TYPE_Incindiary), d))
    assert profile_bl1.items.element_frame(bl1_clipper, "weapon") == "fire1"
    bl1_plain_gun = ns(**{**vars(bl1_clipper), "StaticGetWeaponDamageType": lambda d: (ns(DamageType=bl1_dmg_enum.DAMAGE_TYPE_Unknown), d)})
    assert profile_bl1.items.element_frame(bl1_plain_gun, "weapon") == ""
    # its level: a stat of its own (the icon: the mark alone) - none without an element, BL2's never
    assert profile_bl1.items.element_level(bl1_clipper, "weapon") == 1 and profile_bl1.items.element_level(bl1_plain_gun, "weapon") == 0
    assert profile_bl1.items.element_level(ns(GetTechIconFrame=lambda: 3.0, CalculateItemTechLevel=lambda: 2), "grenade") == 2
    assert profile_bl1.items.element_level(ns(GetTechIconFrame=lambda: 0.0, CalculateItemTechLevel=lambda: 2), "shield") == 0
    assert profile_bl2.items.element_level(bl1_clipper, "weapon") == 0
    # a barrel's element (its explosion's damage type): its element's mark ("exp0") - not learned from the weapons
    assert profile_bl1.items.damage_type_frame("DAMAGE_TYPE_Explosive") == "exp0" and profile_bl1.items.damage_type_frame("DAMAGE_TYPE_Unknown") == ""
    # the markers' actors, each game's way (no feature flags): BL2's for a co-op client only, BL1's always - and its exits
    assert (profile_bl2.missions.level_lookups(False), profile_bl2.missions.level_lookups(True), profile_bl1.missions.level_lookups(False)) == (
        {}, {"waypoints": "WillowWaypoint"}, {"waypoints": "WillowWaypoint", "exits": "PersistentTransitionLandmark"})
    assert profile_bl2.missions.markers(None, None, None) is None, "BL2: the tracker's waypoint components"
    # the game's images, each game's routes (the server knows none): not one of them -> None; BL1 has no skill icon textures
    assert profile_bl2.assets.serve("/nope.png") is None and profile_bl1.assets.serve("/nope.png") is None
    assert profile_bl1.assets.serve("/icon/SharedSkillIcons_Soldier.SkillIcon-Able.png") is None and profile_bl1.assets.textures_ready()
    assert profile_bl2.missions.current_objectives([1], 3) == [1] and profile_bl1.missions.current_objectives([1], 3) == [0, 1, 2]
    # an objective remembering its items (bRememberItemsWithinObjective): a bitmask, its count the bits set - Hunter's
    # Grotto's eggs (_work/dev/tools/probes/probe_objective_bits.txt: 611975230 = 12 of 23); a plain count as is; a negative int
    # (the 32nd bit set) counted as its 32 bits
    eggs_objective, queen_objective = ns(bRememberItemsWithinObjective=True), ns(bRememberItemsWithinObjective=False)
    eggs_entry = ns(MissionDef=ns(ObjectiveDefs=[eggs_objective, queen_objective]), ObjectivesProgress=[611975230, 1])
    assert profile_bl2.missions.progress(eggs_entry) == (12, 1), profile_bl2.missions.progress(eggs_entry)
    eggs_entry.ObjectivesProgress = [-2147483647, 0]
    assert profile_bl2.missions.progress(eggs_entry) == (2, 0), profile_bl2.missions.progress(eggs_entry)
    assert not {"tacmap", "scan", "fontlibrary", "missionsteps", "waypointmarkers", "learnedelements"} & (
        profile_bl2.features | profile_tps.features | profile_bl1.features), "features: systems a game has - only"
    # its containers looted: no longer usable (probe_bl1_looted: bCanBeUsed a flag, no animation state)
    assert profile_bl1.objects.is_looted(ns(bCanBeUsed=False), False) and not profile_bl1.objects.is_looted(ns(bCanBeUsed=True), False)
    # its quest givers: their missions on the object; one offered = eligible (the game's word) and not picked up yet
    # its local player in a vehicle: no MyWillowPawn - the driver of the pawn it controls (the vehicle, or its seat)
    bl1_me = ns(Name="WillowPlayerPawn_0")
    assert profile_bl1.pawns.local(ns(MyWillowPawn=None, Pawn=ns(Driver=bl1_me))) is bl1_me
    assert profile_bl1.pawns.local(ns(MyWillowPawn=bl1_me, Pawn=ns(Driver=None))) is bl1_me
    assert profile_bl2.pawns.local(ns(MyWillowPawn=bl1_me)) is bl1_me
    # its map exits: a map changer's destination from the level's script - its event's output links to the map change
    # action's DefaultMap (W_Arid_P: Default_MapChanger -> ... -> WillowSeqAct_PrepareMapChangeFromDefinition)
    bl1_changer = ns(_get_address=lambda: 0xC1)
    bl1_change = ns(_get_address=lambda: 0xC4, Class=ns(Name="WillowSeqAct_PrepareMapChangeFromDefinition"), DefaultMap="Dry_P", OutputLinks=[])
    bl1_gate = ns(_get_address=lambda: 0xC3, Class=ns(Name="SeqAct_Gate"), OutputLinks=[ns(Links=[ns(LinkedOp=bl1_change)])])
    bl1_used = ns(_get_address=lambda: 0xC2, Name="SeqEvent_Used_0", Originator=bl1_changer, Class=ns(Name="SeqEvent_Used"),
                  OutputLinks=[ns(Links=[ns(LinkedOp=bl1_gate)])])
    bl1_sdk = sys.modules["unrealsdk"]
    bl1_real_find_all, bl1_real_map_name = getattr(bl1_sdk, "find_all", None), profile_bl1.world.map_name
    bl1_sdk.find_all = lambda cls, exact=True: [bl1_used, ns(Name="Default__SequenceEvent", Originator=None)]
    profile_bl1.world.map_name = lambda wi_obj: "Arid_P"
    try:
        assert profile_bl1.objects._destination(bl1_changer) == "Dry_P"
        assert profile_bl1.objects._destination(ns(_get_address=lambda: 0xC9)) == "", "not a changer: none"
        # a level change (util.level_changed: the profile's reset registered with it) - its events indexed again, not
        # kept by the area's name (stale after a save-quit-continue in the same area)
        from helios_tracker.util import level_changed as reset_level, on_level_change as on_reset  # noqa: PLC0415
        reset_hits: list = []
        on_reset(lambda: reset_hits.append(1))
        real_profile = game_profiles.GAME
        game_profiles.GAME = profile_bl1
        try:
            reset_level()
        finally:
            game_profiles.GAME = real_profile
        assert reset_hits == [1] and not profile_bl1.objects._events_indexed and not profile_bl1.objects._destination_map, "reset with the level"
        assert profile_bl1.objects._destination(bl1_changer) == "Dry_P", "indexed again"
    finally:
        bl1_sdk.find_all, profile_bl1.world.map_name = bl1_real_find_all, bl1_real_map_name
    assert profile_bl2.objects.exit(bl1_changer) == ("", "")
    # its vehicles' names: their own fields (no VehicleDef, no GetCustomizableName - the record had failed)
    assert profile_bl1.pawns.vehicle_name(ns(DisplayName="", VehicleNameString="Runner")) == "Runner"
    assert profile_bl2.pawns.vehicle_name(ns(VehicleDef=ns(DisplayName="Runner"))) == "Runner"
    assert profile_bl1.objects.directives(ns(MissionDirectives=["d"])) == ["d"] and profile_bl2.objects.directives(ns(Directives=ns(MissionDirectives=["d"]))) == ["d"]
    bl1_eligibility = enum.IntEnum("EMissionEligibility", ["ME_Eligible", "ME_Ineligible_Level", "ME_Ineligible_Dependencies", "ME_Ineligible_Other"], start=0)
    bl1_tk = ns(Name="tk", _get_address=lambda: 0x7001)  # (missions: game objects - the eligibility cached by address)
    bl1_other = ns(Name="other", _get_address=lambda: 0x7002)
    bl1_eligibility_calls = []
    bl1_board_pc = ns(GetMissionEligibility=lambda m: bl1_eligibility_calls.append(m.Name) or (
        bl1_eligibility.ME_Eligible if m.Name == "tk" else bl1_eligibility.ME_Ineligible_Other))
    assert profile_bl1.missions.offered(bl1_board_pc, bl1_tk, "", False), "eligible, not taken: its !"
    assert not profile_bl1.missions.offered(bl1_board_pc, bl1_tk, "", True), "eligible but picked up already"
    assert not profile_bl1.missions.offered(bl1_board_pc, bl1_other, "", False)
    assert profile_bl1.missions.offered(bl1_board_pc, bl1_tk, "", False) and bl1_eligibility_calls == ["tk", "other"], (
        "eligibility read once per mission while the log stays the same (a call per giver mission per second)", bl1_eligibility_calls)
    assert profile_bl2.missions.offered(None, "m", "begin", False) and not profile_bl2.missions.offered(None, "m", "", False)
    # a profile method's failure logged (once per method and exception type), then raised as before: its callers keep
    # their defaults, but a method wrong for a game no longer fails silently (profiles.md point 1)
    profile_util = sys.modules["helios_tracker.util"]
    profile_real_log, profile_entries = profile_util.log_error, []
    profile_util.log_error = lambda where, ex: profile_entries.append((where, type(ex).__name__))
    try:
        profile_logged = game_profiles.make_profile("BL2")
        for profile_bad in (None, ns(), ns(GetStreamingPersistentMapName=None)):  # (two AttributeErrors, a TypeError)
            try:
                profile_logged.world.map_name(profile_bad)
            except Exception:  # noqa: BLE001, S110
                pass
    finally:
        profile_util.log_error = profile_real_log
    assert profile_entries == [("games.World.map_name", "AttributeError"), ("games.World.map_name", "TypeError")], (
        "logged once per exception type", profile_entries)
    assert profile_logged.world.map_name(ns(GetStreamingPersistentMapName=lambda: "Ice_P")) == "Ice_P", "and works as before"
    # its class name: the globals' PlayerCharacters[] by the player info's CharacterName (no identifier definitions: "Mordecai
    # ?") - another player's on a co-op client too: no controller (not replicated)
    bl1_globals = ns(PlayerCharacters=[ns(CharacterClassName="Soldier", DefaultCharacterName="Roland"),
                                       ns(CharacterClassName="Hunter", DefaultCharacterName="Mordecai")])
    bl1_real_find_object = sys.modules["unrealsdk"].find_object
    sys.modules["unrealsdk"].find_object = lambda cls, path: bl1_globals if cls == "GlobalsDefinition" else None
    try:
        assert profile_bl1.pawns.class_name(None, ns(CharacterName=1)) == {"cls": "Hunter", "char": "Mordecai"}
    finally:
        sys.modules["unrealsdk"].find_object = bl1_real_find_object
    # its missions not picked up: the log's entries, then every other mission loaded, not started - offered: eligible
    # a mission's area: its turn-in waypoint's level (else its target's), named as the map's title is
    real_level_name = sys.modules["helios_tracker.collector"].level_name
    sys.modules["helios_tracker.collector"].level_name = lambda m: {"Arid_P": "Arid Badlands"}.get(m, "")
    try:
        assert profile_bl1.missions.home(ns(TurnInWaypointDefinition=ns(PersistentLevelName="Arid_P"), TargetWaypointDefinition=None)) == {
            "a": "Arid Badlands", "map": "Arid_P"}
        assert profile_bl1.missions.home(ns(TurnInWaypointDefinition=ns(PersistentLevelName="None"),
                                           TargetWaypointDefinition=ns(PersistentLevelName="Arid_P")))["a"] == "Arid Badlands"
        assert profile_bl1.missions.home(ns(TurnInWaypointDefinition=None, TargetWaypointDefinition=ns(PersistentLevelName="Nowhere_P"))) is None
    finally:
        sys.modules["helios_tracker.collector"].level_name = real_level_name
    bl1_offered = game_profiles.bl1.missions._NotPickedUp(bl1_tk, bl1_board_pc, profile_bl1.missions._eligible_for)
    assert profile_bl1.missions.status(bl1_offered) == "NotStarted" and profile_bl1.missions.progress(bl1_offered) == ()
    assert bl1_offered.bHeardKickoff and not game_profiles.bl1.missions._NotPickedUp(bl1_other, bl1_board_pc, profile_bl1.missions._eligible_for).bHeardKickoff
    assert profile_bl2.items.element_frame(ns(ElementalFrame="shock"), "weapon") == "shock" and profile_bl2.items.element_frame(ns(ElementalFrame="None"), "weapon") == ""
    assert profile_bl2.items.zippy_frame(ns(GetZippyFrame=lambda: "comm")) == "comm"
    assert profile_bl1.items.card_level(bl1_gun, 6) == 4 and profile_bl2.items.card_level(bl1_gun, 6) == 6
    bl1_player = {"local": True}
    profile_bl1.skills._player_skills(bl1_ctrl, bl1_player, {})
    bl1_root, bl1_left = bl1_player["skills"]
    assert bl1_player["skillPoints"] == 2 and bl1_root.get("root") and [c and c["n"] for c in bl1_root["tiers"][0]["cells"]] == [None, "Bloodwing"], bl1_player
    assert bl1_left["pts"] == 2 and bl1_left["tiers"] == [{"need": 5, "cells": [bl1_left["skills"][0], None]}] and bl1_left["skills"][0]["g"] == 2, bl1_left
    assert bl1_left["raw"] == 1, "no game name for its branches: its own, marked"
    bl1_named = {"local": True}
    profile_bl1.skills._player_skills(bl1_ctrl, bl1_named, {}, {"SKILLBRANCH_Left": "SNIPER"})
    assert bl1_named["skills"][1]["n"] == "SNIPER" and "raw" not in bl1_named["skills"][1], bl1_named["skills"][1]
    bl1_iconed = {"local": True}
    profile_bl1.skills._player_skills(
        bl1_ctrl, bl1_iconed, {}, {}, {("SKILLBRANCH_Left", 0, 0): "menu.skills.mordecai.icon4.on"})
    assert bl1_iconed["skills"][1]["tiers"][0]["cells"][0]["ic"] == "menu.skills.mordecai.icon4.on", bl1_iconed["skills"][1]
    assert "ic" not in bl1_iconed["skills"][0]["tiers"][0]["cells"][1], "no icon for that cell: none"
    # BL1's pawn names: its balance's grade's (GradeIndex), none without a balance - then its own AIPawnName as the guess
    bl1_skag = ns(BalanceDefinitionState=ns(GradeIndex=1, BalanceDefinition=ns(Grades=[
        ns(GradeModifiers=ns(DisplayName="Skag Pup")), ns(GradeModifiers=ns(DisplayName="Adult Skag"))])), AIPawnName="None")
    bl1_claptrap = ns(BalanceDefinitionState=ns(GradeIndex=0, BalanceDefinition=None), AIPawnName="ClapTrap")
    assert (profile_bl1.pawns.name(bl1_skag), profile_bl1.pawns.raw_name(bl1_skag)) == ("Adult Skag", "")
    assert (profile_bl1.pawns.name(bl1_claptrap), profile_bl1.pawns.raw_name(bl1_claptrap)) == ("", "ClapTrap")
    # BL1's level names: its level list's entries, as properties (gd_globals.General.LevelList, offline)
    profile_levels = ns(LevelList=[ns(PersistentMap="arid_p", LevelName="Arid Badlands"), ns(PersistentMap="Arid_SkagGully_P", LevelName="Skag Gully")])
    assert profile_bl1.world.level_name_in(profile_levels, "Arid_P") == "Arid Badlands" and profile_bl1.world.level_name_in(profile_levels, "Nope_P") == ""
    assert profile_bl2.world.level_name_in(ns(GetFriendlyLevelNameFromMapName=lambda m: {"Ice_P": "Three Horns - Divide"}.get(m, "")), "Ice_P") == "Three Horns - Divide"
    # BL1's map placement (bl1map.placement: from its anchor and its shape's size alone) against the game's own: Arid's
    # map objects, world -> TransformedLocation (0-1) x ClipSize (_work/dev/tools/probes/probe_bl1_map.txt) - within 1.5 movie px
    from helios_tracker.games.bl1.files import bl1map as placement_map  # noqa: PLC0415
    arid_anchor = placement_map.Anchor("Arid", -28388.717, -10011.951, 32, 58.2, 233.131, 1024, 512)
    arid_center, arid_upp = placement_map.placement(arid_anchor, (779.5, 352.2))
    for (wx, wy), (mu, mv) in (((-11696.0, 32992.0), (0.860, 0.241)), ((-45536.0, -2512.0), (0.563, 0.871)),
                               ((-4980.142, -68936.484), (0.006, 0.122)), ((-12118.424, 32065.379), (0.852, 0.249)),
                               ((-46811.902, -29426.098), (0.338, 0.896))):
        arid_mx, arid_my = (wy - arid_center[1]) / arid_upp, -(wx - arid_center[0]) / arid_upp
        assert abs(arid_mx - mu * 779.5) < 1.5 and abs(arid_my - mv * 352.2) < 1.5, ((wx, wy), (arid_mx, arid_my), (mu * 779.5, mv * 352.2))
    assert profile_bl2.world.movie_no_skip(ns(bForceNoSkip=1)) is True and profile_bl1.world.movie_no_skip(ns()) is False
    try:
        game_profiles.make_profile("BL3")
        raise AssertionError("an unknown game: no profile")
    except RuntimeError:
        pass
    assert (level["zmin"], level["zmax"]) == (-4096, 12288), level
    fog = level.get("fog")
    assert fog and fog["url"] == f"/image/{level['id']}/1" and fog["pieces"][0][0] == "sanctuary_pwda_1", fog  # (the fake level: Sanctuary)
    state = json.loads(hub.latest("state"))
    # the pawns: their descriptions apart ("pawninfo", on change), the state what moves - merged as the page does
    pawn_infos = {p["i"]: p for p in json.loads(hub.latest("pawninfo"))["pawns"]}  # (records: a list, by "i")
    # rows, compact: [id, x, y, z, health if not full, {the rest} if any] (data.js movingOf), the max in the description
    def state_row(row: list, info: dict) -> dict:
        row_id, row_x, row_y, row_z, *row_more = row
        row_h = row_more.pop(0) if row_more and isinstance(row_more[0], (int, float)) else None
        row_extra = row_more[0] if row_more else {}
        assert len(row_more) <= 1 and isinstance(row_extra, dict), ("a state row", row)
        assert set(row_extra) <= {"r", "s", "ox", "vac", "rs", "dn", "dd", "mn", "ct", "bo", "dv", "ak", "ps", "mk"}, ("only what moves", row)
        assert row_h != info.get("m") and row_extra.get("s", -1) != info.get("sm"), ("full: left out", row, info)
        return {**info, **row_extra, "i": row_id, "x": row_x, "y": row_y, "z": row_z,
                **({"h": info["m"] if row_h is None else row_h} if info.get("m") else {}),
                **({"s": row_extra.get("s", info["sm"])} if info.get("sm") else {})}

    state_pawns = [state_row(row, pawn_infos[row[0]]) for row in state["pawns"]]
    assert state["pawns"][0][:4] == ["100", 10635, 5702, 3690], ("[id, x, y, z]", state["pawns"][0])
    assert json.dumps(state["pawns"]).count("100.0") == 0, ("health: no .0", state["pawns"])
    kinds = {p["n"]: p["k"] for p in state_pawns}
    assert "Claptrap" not in kinds, ("a hidden pawn: not shown", kinds)
    assert all(("r" in p) == (p["k"] in ("me", "player")) for p in state_pawns), ("a heading: the players' only", state_pawns)
    assert not any(p.get("raw") for p in state_pawns), state_pawns  # both have game names
    assert all(p.get("l") == 12 for p in state_pawns), state_pawns
    assert state["hz"] == 10.0 and "t" in state, state
    assert "pickups" not in state and "pickups" in json.loads(hub.latest("pickups")), "the pickups: a channel of their own"
    shields = {p["n"]: (p.get("s"), p.get("sm")) for p in state_pawns}
    assert shields == {"Zer0": (60.0, 120.0), "Bullymong": (25.0, 50.0)}, shields  # properties / functions
    assert kinds == {"Zer0": "me", "Bullymong": "enemy"}, kinds
    print(f"  collector: level {level['name']!r} {level['status']}, pawns {kinds}")
    (player,) = json.loads(hub.latest("players"))["players"]
    (gun,) = player["equipped"]
    assert (player["n"], player["local"], player["cls"], player["inventory"]) == ("Zer0", True, "Assassin", "full"), player
    assert "clsRaw" not in player and player["char"] == "Zer0", player  # localized, via CharacterClassId
    assert player["xp"] == [7851, 8861], player["xp"]  # in this level / the level's size
    # (stats: [key, the card's value, the current one, extra] - the fake has no BaseValue twins: the current for both)
    assert gun["k"] == "weapon" and gun["stats"][0] == ["damage", 512, 512, 3] and gun["slot"] == 1, gun
    # the owner's bonuses: each stat's card value (its *BaseValue twin) and the current one (skills, class mod,
    # relic) - a faster reload (2.25 s -> 1.8 s), more damage (126.4 -> 354.3), the rest without a twin: the same
    boosted = ns(InstantHitDamage=354.3, InstantHitDamageBaseValue=126.4, ProjectilesPerShot=1.0, FireInterval=0.2,
                 FireIntervalBaseValue=0.25, ClipSize=16.0, ReloadTime=1.8, ReloadTimeBaseValue=2.25,
                 InstantHitDamageTypeDefinitions=[])
    from helios_tracker import inspector as stats_insp  # noqa: PLC0415 - (insp: imported further down)
    boosted_stats = {s[0]: s[1:3] for s in stats_insp._stats(boosted, "weapon")}
    assert boosted_stats == {"damage": [126, 354], "fireRate": [4.0, 5.0], "magazine": [16, 16], "reload": [2.25, 1.8]}, \
        ("the card's value, then with the owner's bonuses", boosted_stats)
    assert (gun["type"], gun["maker"]) == ("Sub-Machine Gun", "Hyperion+"), gun
    parts = {slot: (name, group, text) for slot, name, group, text in gun["parts"]}
    assert parts["Barrel"] == ("SMG_Barrel_Hyperion", "Barrel", "") and parts["Title"][2] == "Bitch", parts
    # its Gibbed code: the game's serial, unique id cleared, check written, trailing 0xFF dropped (decoded by Gibbed's
    # format: the Law, all its parts - _work/dev/tools/probes/probe_serial2.txt); the Pre-Sequel's prefix; none in Assault on Dragon
    # Keep (no Gibbed editor), nor for a serial not full, nor without one (the fake shield)
    law_code = "BL2(hwAAAADNoQCHRwJABoFAQsOIhRENIwHG/////9Iw/v9Pw4hAgg3j)"
    assert gun["gib"] == law_code, gun.get("gib")
    from helios_tracker import games  # noqa: PLC0415
    games.GAME = games.make_profile("TPS")
    assert stats_insp.gibbed_code(weapon) == "BLOZ" + law_code.removeprefix("BL2"), stats_insp.gibbed_code(weapon)
    games.GAME = games.make_profile("AoDK")
    assert stats_insp.gibbed_code(weapon) == "", "no Gibbed editor for Assault on Dragon Keep"
    games.GAME = games.make_profile("BL2")
    skin_serial = ns(State=serial_state.SNS_Full, Buffer=tuple(bytes.fromhex(  # a BanditTech skin's: 16 bytes left
        "07a3123038ffff0021014208e0ff04c2" + "ff" * 24)))
    assert stats_insp.gibbed_code(ns(CreateSerialNumber=lambda: skin_serial)) == "BL2(BwAAAADUWgAhAUII4P8Ewg==)"
    assert stats_insp.gibbed_code(ns(CreateSerialNumber=lambda: ns(State=serial_state.SNS_Empty, Buffer=(255,) * 40))) == ""
    assert stats_insp.gibbed_code(shield) == "", "no serial: no code"
    (obj,) = json.loads(hub.latest("objects"))["objects"]
    assert obj["n"] == "Incendiary Barrel" and "raw" not in obj and obj["d"] == "IO_FireBarrel", obj
    # a sublevel streamed in after the tick's levels were read (collector._levels): its objects' spawn hooks come before
    # the next tick - the levels read again on the miss, the object counted (not left to the next objects scan, 120 s)
    c._world_levels, c._levels_reread = None, False  # (a tick's start)
    c._levels()
    streamed_late_level = ns(Class=ns(Name="Level"), _get_address=lambda: 0x9003)
    wi.StreamingLevels.append(ns(LoadedLevel=streamed_late_level))
    streamed_late_io = ns(**{**vars(barrel), "Name": "WillowInteractiveObject_77", "_get_address": lambda: 0x5E1,
                             "Outer": streamed_late_level})
    c.object_spawned(streamed_late_io)
    assert c._object_records.get((0x5E1, "WillowInteractiveObject_77")) is not None, "a sublevel streamed in since: skipped"
    assert not c._in_world(merged_io), "the merged level: still outside the world after the levels were read again"
    wi.StreamingLevels.pop()
    del c._object_records[(0x5E1, "WillowInteractiveObject_77")]
    c._objects.pop((0x5E1, "WillowInteractiveObject_77"), None)
    # no balance name, no target name: its definition's map hover header (the Pre-Sequel's oxygen source - it came out
    # "Oxygen Cracks ?", its definition's name)
    oxygen_io = ns(**{**vars(barrel), "_get_address": lambda: 0x5F0, "BalanceDefinitionState": None,
                      "InteractiveObjectDefinition": ns(Name="IO_OxygenCracks", StatusMenuMapInfoBoxHeader="Oxygen Source",
                                                        _path_name=lambda: "GD_Co_AirDome.InteractiveObjects.IO_OxygenCracks")})
    oxygen_rec = col.Collector._object_record(oxygen_io)
    assert oxygen_rec["n"] == "Oxygen Source" and "raw" not in oxygen_rec, oxygen_rec
    # a map exit (a LevelTravelStation): where it leads, the game's words - its header only says "Map Exit" (the user)
    exit_io = ns(**{**vars(oxygen_io), "_get_address": lambda: 0x5F1, "LevelTravelMapDisplayName": "Exit to %s",
                    "TravelDefinition": ns(DestinationStationDefinition=ns(DisplayName="Frostburn Canyon")),
                    "InteractiveObjectDefinition": ns(Name="LevelTravelMachine", StatusMenuMapInfoBoxHeader="Map Exit",
                                                      _path_name=lambda: "GD_GameSystemMachines.InteractiveObjects.LevelTravelMachine")})
    # out of sight: hidden, or every mesh of it hidden in game (BL1's T.K.'s Food once picked up - its actor not hidden)
    seen_mesh = lambda hidden: ns(Class=ns(Name="StaticMeshComponent"), HiddenGame=hidden)  # noqa: E731
    seen_cyl = ns(Class=ns(Name="CylinderComponent"), HiddenGame=True)
    assert col.Collector._out_of_sight(ns(bHidden=False, Components=[seen_cyl, seen_mesh(True)])), "its mesh hidden"
    assert not col.Collector._out_of_sight(ns(bHidden=False, Components=[seen_cyl, seen_mesh(False)])), "its mesh shown"
    assert not col.Collector._out_of_sight(ns(bHidden=False, Components=[seen_cyl])), "no mesh: as its actor"
    assert col.Collector._out_of_sight(ns(bHidden=True, Components=[]))
    exit_rec = col.Collector._object_record(exit_io)
    assert exit_rec["n"] == "Exit to Frostburn Canyon" and "raw" not in exit_rec, exit_rec
    # a boss: the boss bar's pawn (GRI.BossPawn while bHasBossBar - Deadlift: its AI class has no bBoss), kept for the level
    boss_gri = ns(bHasBossBar=False, BossPawn=ns(_get_address=lambda: 0xB055))
    c._note_boss(ns(GRI=boss_gri))
    assert (c.level_id, 0xB055) not in c._boss_pawns, "no boss bar: no boss"
    boss_gri.bHasBossBar = True
    c._info[0xB055] = {"i": "b055", "k": "enemy", "n": "Deadlift"}
    c._note_boss(ns(GRI=boss_gri))
    assert (c.level_id, 0xB055) in c._boss_pawns and c._info[0xB055].get("boss") == 1, ("the boss bar's pawn", c._info[0xB055])
    c._info.pop(0xB055)
    # the areas: the game's names (none for a fog of war only one), the ones uncovered (pc.DiscoveredWorldAreas)
    areas = json.loads(hub.latest("areas"))["areas"]
    assert areas == [{"k": "southernshelf_pwda_4", "x": 100, "y": -200, "z": 30, "r": 4644, "n": "Wreck Of The Ice Sickle"},
                     {"k": "southernshelf_pwda_3", "x": 100, "y": -200, "z": 30, "r": 5908}], areas
    real_get_pc = col.get_pc
    # listed = discovered (_work/dev/tools/probes/probe_fog.txt: HasBeenUncovered False on every entry, visited ones too)
    col.get_pc = lambda **k: ns(DiscoveredWorldAreas=[ns(DiscoveryName="SouthernShelf_PWDA_3", HasBeenUncovered=False),
                                                      ns(DiscoveryName="GLACIAL_PWDA_4", HasBeenUncovered=False)],
                                FullyExploredAreas=["Glacial_P"])
    c._publish_areas()
    msg = json.loads(hub.latest("areas"))
    assert [a.get("u") for a in msg["areas"]] == [None, 1] and "full" not in msg, ("discovered: listed, by short name", msg)
    assert msg["seen"] == [], ("the fog pieces discovered: none of Sanctuary's", msg["seen"])
    col.get_pc = lambda **k: ns(DiscoveredWorldAreas=[ns(DiscoveryName="SANCTUARY_PWDA_0")], FullyExploredAreas=[])
    c._publish_areas()
    msg = json.loads(hub.latest("areas"))
    assert msg["seen"] == ["sanctuary_pwda_0"], ("a fog piece discovered, its actor loaded or not", msg["seen"])
    col.get_pc = lambda **k: ns(DiscoveredWorldAreas=[], FullyExploredAreas=[level["map"].upper()])
    c._publish_areas()
    msg = json.loads(hub.latest("areas"))
    assert msg.get("full") == 1 and all(a.get("u") for a in msg["areas"]), ("a fully explored map: every area", msg)
    col.get_pc = real_get_pc
    # A skill's stats (_work/dev/tools/probes/probe_skill_stats2.txt): GetSkillEffectPresentations(grade, ctrl, out lines) -> the
    # game's text, value, display flags; cached per (skill, grade, player level)
    from helios_tracker import inspector as insp  # noqa: PLC0415

    # Pickup amounts (amounts.py: the tooltip's "$ 22", "18 rounds"), worked out from the definitions as the game has
    # them (_work/dev/tools/probes/probe_pickup_amounts2.txt): cash - its external BaseCredits slot, 10 x 1.25 x 1.12^ExpLevel (its own
    # effect: scale 0); ammo - AmmoAmount (36 in playthrough 2, else 18) x the co-op sharing share (0.5 if cloned for it)
    import enum  # noqa: PLC0415

    from helios_tracker.amounts import pickup_amount  # noqa: PLC0415

    class AmtMod(enum.IntEnum):
        MT_Scale = 0
        MT_PreAdd = 1
        MT_PostAdd = 2

    class AmtOp(enum.IntEnum):
        OPERATOR_EqualTo = 0

    def amt_data(const=0.0, scale=1.0, attr=None, init=None):  # noqa: ANN001, ANN202
        return ns(BaseValueConstant=const, BaseValueScaleConstant=scale, BaseValueAttribute=attr, InitializationDefinition=init)

    def amt_attr(resolver_class, **fields):  # noqa: ANN001, ANN003, ANN202
        return ns(Class=ns(Name="AttributeDefinition"), ValueResolverChain=[ns(Class=ns(Name=resolver_class), **fields)])

    def amt_formula(mult, level, power, offset):  # noqa: ANN001, ANN202
        return ns(RandomVariance=ns(bEnabled=False), ConditionalInitialization=ns(bEnabled=False),
                  ValueFormula=ns(bEnabled=True, Multiplier=mult, Level=level, Power=power, Offset=offset))

    def amt_if(attr, const, then, default):  # noqa: ANN001, ANN202
        return ns(bEnabled=True, DefaultBaseValue=default, ConditionalExpressionList=[ns(BaseValueIfTrue=then, Expressions=[
            ns(AttributeOperand1=attr, ComparisonOperator=AmtOp.OPERATOR_EqualTo, AttributeOperand2=None, ConstantOperand2=const)])])

    cash_calc = amt_formula(amt_data(1.0, attr=amt_attr("ConstantAttributeValueResolver", ConstantValue=1.25)),
                            amt_data(attr=amt_attr("ConstantAttributeValueResolver", ConstantValue=1.12)),
                            amt_data(1.0, attr=amt_attr("ObjectPropertyAttributeValueResolver", PropertyName="ExpLevel")), amt_data())
    cash_slot_attr = amt_attr("AttributeSlotEffectAttributeValueResolver", SlotName="BaseCredits")
    cash_def = ns(ExternalAttributeEffects=[ns(ModifierType=AmtMod.MT_PreAdd, BaseModifierValue=amt_data(0.0, 0.0, attr=cash_slot_attr))],
                  AttributeSlotEffects=[ns(SlotName="BaseCredits", bExternalSlot=True, ModifierType=AmtMod.MT_PostAdd,
                                           BaseModifierValue=amt_data(0.0, 10.0, init=cash_calc), PerGradeUpgrade=amt_data(0.0, 0.1, init=cash_calc))],
                  AttributeSlotBaseGrade=amt_data(1.0), AttributeSlotUpgrades=[ns(SlotName="BaseCredits", GradeIncrease=0)])
    cash_inv = ns(ExpLevel=5, DefinitionData=ns(ItemDefinition=cash_def))
    assert pickup_amount(cash_inv, 1) == 23, ("cash: 22.03, rounded up as the game credits it", pickup_amount(cash_inv, 1))
    playthrough_attr = amt_attr("PlayThroughCountAttributeValueResolver", IncludePlaythroughThree=0)
    ammo_amount = amt_attr("ConditionalAttributeValueResolver", ValueExpressions=amt_if(playthrough_attr, 2.0, amt_data(36.0), amt_data(18.0)))
    shared_attr = amt_attr("ObjectPropertyAttributeValueResolver", PropertyName="ClonedForSharing")
    ammo_share = ns(RandomVariance=ns(bEnabled=False), ValueFormula=ns(bEnabled=False), ConditionalInitialization=amt_if(
        shared_attr, 1.0, amt_data(1.0, attr=amt_attr("ConstantAttributeValueResolver", ConstantValue=0.5)), amt_data(1.0)))
    ammo_def = ns(ExternalAttributeEffects=[ns(ModifierType=AmtMod.MT_PostAdd, BaseModifierValue=amt_data(init=amt_formula(
        amt_data(attr=ammo_amount), amt_data(init=ammo_share), amt_data(1.0), amt_data())))], AttributeSlotEffects=[])
    ammo_inv = ns(ExpLevel=6, ClonedForSharing=0.0, DefinitionData=ns(ItemDefinition=ammo_def))
    ammo_amounts = [pickup_amount(ammo_inv, 1), pickup_amount(ammo_inv, 2), pickup_amount(ammo_inv, 3)]
    assert ammo_amounts == [18, 36, 36], ("ammo by playthrough (the third counts as 2)", ammo_amounts)
    ammo_inv.ClonedForSharing = 1.0
    assert pickup_amount(ammo_inv, 1) == 9, ("co-op: a share", pickup_amount(ammo_inv, 1))
    assert pickup_amount(ammo_inv, 0) is None, "no playthrough known: no amount"

    # Item records by the item object (inspector._ItemCache: the backpack's, gear on the ground's - dropped / picked up,
    # the same object, the same record): kept while it lives, not its record any more once destroyed (its WeakPointer
    # dead - even with another object at its address since), swept then
    cache_inv = ns(_get_address=lambda: 0x7700, Class=ns(Name="WillowWeapon"))
    item_cache = insp._ItemCache()
    cache_rec = item_cache.put(cache_inv, {"i": "7700", "n": "Gun"})
    assert item_cache.get(cache_inv) is cache_rec, "kept while it lives"
    next(iter(item_cache._entries.values()))[0].o = None  # (destroyed: its WeakPointer dead)
    assert item_cache.get(cache_inv) is None, "destroyed: not its record any more"
    item_cache.sweep()
    assert not item_cache._entries, "destroyed: swept"
    assert insp.is_gear(ns(Class=ns(Name="WillowShield", SuperField=None))), "a shield: gear (its card on the ground)"
    assert not insp.is_gear(ns(Class=ns(Name="WillowUsableItem", SuperField=None))), "ammo, cash: not gear"

    calls = []

    def presentations(grade, ctrl, out):  # noqa: ANN001, ANN202
        calls.append(grade)
        import enum  # noqa: PLC0415

        class Rounding(enum.IntEnum):  # (int-based like the game's)
            ATTRROUNDING_IntRound = 0
            ATTRROUNDING_Float = 1

        class Sign(enum.IntEnum):
            SIGNSTYLE_AsIs = 0
            SIGNSTYLE_Positive = 1
        pres = ns(Description="Gun Damage: $NUMBER$", bDisplayAsPercentage=True, bDisplayPercentAsFloat=False,
                  bDisplayAsInverse=False, bDontDisplayNumber=False, bDontDisplayPlusSign=False, SignStyle=Sign.SIGNSTYLE_AsIs,
                  RoundingMode=Rounding.ATTRROUNDING_Float, FloatPrecision=1, Prefix="", Suffix="")
        return (Ellipsis, [ns(AttributePresentation=pres, ModifierValue=0.06 * grade, bShouldDisplay=True),
                           ns(AttributePresentation=pres, ModifierValue=1.0, bShouldDisplay=False)])
    onslaught = ns(_get_address=lambda: 0x5A11, GetSkillEffectPresentations=presentations)
    stat_ctrl = ns(PlayerReplicationInfo=ns(ExpLevel=30))
    fx = insp._skill_stats(onslaught, stat_ctrl, 2)
    assert fx == [{"d": "Gun Damage: $NUMBER$", "v": 0.12, "pct": 1, "fl": 1, "fp": 1}], fx
    assert insp._skill_stats(onslaught, stat_ctrl, 2) == fx and calls == [2], ("cached", calls)
    # An item card's lines (_work/dev/tools/probes/probe_weapon_card.txt): WeaponCardModifierStats, the same entries; a name part's red
    # (_work/dev/tools/probes/probe_weapon_card2.txt: the text from the Description, NoConstraintText or Prefix / Suffix; the colour
    # from TextColor; a line tied to an attribute: its current value on the weapon, by its resolver's property)
    def pres(text, colour=(255, 255, 255), no_number=True, **more):  # noqa: ANN001, ANN202
        return ns(Description=text, NoConstraintText=more.get("nc", ""), bDisplayAsPercentage=False, bDisplayPercentAsFloat=False,
                  bDisplayAsInverse=False, bDontDisplayNumber=no_number, bDontDisplayPlusSign=True, SignStyle="SIGNSTYLE_AsIs",
                  RoundingMode="ATTRROUNDING_IntRound", FloatPrecision=1, Prefix=more.get("pre", ""), Suffix=more.get("suf", ""),
                  bEnableTextColor=True, TextColor=ns(R=colour[0], G=colour[1], B=colour[2]), Attribute=more.get("attr"))
    shot_cost = ns(ValueResolverChain=[ns(PropertyName="ShotCost")])
    # (its element's line: its damage type's own WeaponCardPresentations - marked "el")
    vs_shields = pres("Highly effective vs Shields.", colour=(0, 100, 255))
    vs_shields._get_address = lambda: 0xE1E
    card_gun = ns(ShotCost=2.0, InstantHitDamageTypeDefinitions=[ns(WeaponCardPresentations=[vs_shields])], WeaponCardModifierStats=[
        ns(AttributePresentation=pres("High elemental effect chance."), ModifierValue=0.0, bShouldDisplay=True),
        ns(AttributePresentation=pres("", no_number=False, pre="Consumes [skill]", suf="ammo[-skill] per shot.", attr=shot_cost),
           ModifierValue=1.0, bShouldDisplay=True),
        ns(AttributePresentation=pres("", nc="Deals [skill]bonus elemental damage[-skill]."), ModifierValue=0.0, bShouldDisplay=True),
        ns(AttributePresentation=vs_shields, ModifierValue=0.0, bShouldDisplay=True)])
    card_lines = insp._card_lines(card_gun, "weapon")
    # its elemental chance (_work/dev/tools/probes/probe_element_chance.txt): 20 (shock's base) x 0.6 x 1.4 = 16.8 %; with skills (1.496): 17.95 %
    import enum  # noqa: PLC0415

    class Surface(enum.IntEnum):  # (like the game's: int-based - str() gives the number on Python 3.11+)
        DMGSURFACE_Generic = 0
        DMGSURFACE_Flesh = 1
    shock = ns(_get_address=lambda: 0x5E0C, DamageSurfaceChanceModifiers=[
        ns(SurfaceType=Surface.DMGSURFACE_Flesh, BaseChance=ns(BaseValueConstant=99.0, BaseValueAttribute=None, BaseValueScaleConstant=1.0)),
        ns(SurfaceType=Surface.DMGSURFACE_Generic, BaseChance=ns(BaseValueConstant=20.0, BaseValueAttribute=None, BaseValueScaleConstant=1.0))])
    aegis = ns(Class=ns(Name="WillowWeapon"), InstantHitDamageTypeDefinitions=[ns(StatusEffect=shock)],
               BaseStatusEffectChanceModifier=0.6, BaseStatusEffectChanceModifierBaseValue=0.6,
               StatusEffectChanceModifier=1.496, StatusEffectChanceModifierBaseValue=1.4)
    assert insp._element_chance(aegis) == [16.8, 17.95], insp._element_chance(aegis)
    # its element's name: the game's localization (WillowMenu.int [DamageTypes]), keyed by the DamageType enum's name
    class DamageKind(enum.IntEnum):  # (int-based like the game's)
        DAMAGE_TYPE_Normal = 0
        DAMAGE_TYPE_Shock = 1
    localized = []
    loc_ctrl = ns(Localize=lambda section, key, package: localized.append((section, key, package)) or "shock")
    assert insp._element_name(ns(DamageType=DamageKind.DAMAGE_TYPE_Shock), loc_ctrl) == "shock"
    assert insp._element_name(ns(DamageType=DamageKind.DAMAGE_TYPE_Shock), loc_ctrl) == "shock" and localized == [
        ("DamageTypes", "Shock", "WillowMenu")], ("looked up once", localized)
    missing = ns(Localize=lambda *a: "?INT?WillowMenu.DamageTypes.Normal?")
    assert insp._element_name(ns(DamageType=DamageKind.DAMAGE_TYPE_Normal), missing) == "", "a missing entry: no name"
    # A card line's localization reference ("$WillowGame.ItemCardPresentationDescriptions.CharacterHead": a head's
    # card, seen raw in game): the game's text, looked up once; a missing one: no text, never the reference
    insp_get_pc, loc_calls = insp.get_pc, []
    insp.get_pc = lambda: ns(Localize=lambda section, key, package: loc_calls.append((package, section, key))
                             or ("Unlocks this head." if key == "CharacterHead" else f"?INT?{package}.{section}.{key}?"))
    head_ref = "$WillowGame.ItemCardPresentationDescriptions.CharacterHead"
    assert insp._game_text(head_ref) == "Unlocks this head." == insp._game_text(head_ref) and loc_calls == [
        ("WillowGame", "ItemCardPresentationDescriptions", "CharacterHead")], loc_calls
    assert insp._game_text("$WillowGame.Nope.Missing") == "" and insp._game_text("Deals $5 damage") == "Deals $5 damage"
    insp.get_pc = insp_get_pc
    assert [(ln["d"], ln.get("cur"), ln.get("col"), ln.get("el")) for ln in card_lines] == [
        ("High elemental effect chance.", None, None, None), ("", 2.0, None, None),
        ("Deals [skill]bonus elemental damage[-skill].", None, None, None),
        ("Highly effective vs Shields.", None, "#0064ff", 1)], card_lines
    # A class mod's bonus ranks (_work/dev/tools/probes/probe_skill_bonus.txt): its card's lines whose presentation is a skill's
    def card(path, value):  # noqa: ANN001, ANN202
        return ns(AttributePresentation=ns(_path_name=lambda: path, Name=path.rpartition(".")[2]), ModifierValue=value)
    cmod = ns(ItemCardModifierStats=[card("GD_AttributePresentation.Skills_Soldier.AttrPresent_Steady", 2.02),
                                     card("GD_AttributePresentation.Skills_Soldier.AttrPresent_Pressure", 3.04),
                                     card("GD_AttributePresentation.Weapons.AttrPresent_WeaponReloadSpeed", -0.235)],
              Inventory=None)
    relic = ns(ItemCardModifierStats=[card("GD_AttributePresentation.Skills_Soldier.AttrPresent_Steady", 1.0)], Inventory=cmod)
    real_item_name = insp.item_name
    insp.item_name = lambda i: "Resolute Rifleman" if i is cmod else "Relic"
    assert insp._skill_bonuses(ns(InvManager=ns(ItemChain=relic))) == {
        "steady": [[1, "Relic"], [2, "Resolute Rifleman"]], "pressure": [[3, "Resolute Rifleman"]]}, "bonus ranks, per item"
    insp.item_name = real_item_name
    # A cutscene video (_work/dev/tools/probes/probe_cutscene_watch.txt): told at once with its length; the first frame
    # over a second later clears it; another player's controller's: ignored
    me_pc = ns(_get_address=lambda: 0xC0)
    col.get_pc = lambda **k: me_pc
    real_length = col.movie_length
    col.movie_length = lambda name: 65.0 if name == "Orchid_Intro" else None
    vhub = Hub()
    vc = col.Collector(vhub)
    vc._next_level_check = float("inf")  # (only the video part of its tick)
    vc.movie_started(ns(_get_address=lambda: 0xC1), "Orchid_Intro", False)
    assert "cutscene" not in vhub._channels, "another player's video"
    vc.movie_started(me_pc, "Orchid_Intro", False)
    video = json.loads(vhub.latest("cutscene"))
    assert video["video"] == video["name"] == "Orchid_Intro" and video["len"] == 65.0 and video["at"] > 0, video
    t_now = time.monotonic()
    vc.tick(t_now)
    vc.tick(t_now + 1.5)  # frames still going on after its start (a fade): still playing
    assert json.loads(vhub.latest("cutscene")).get("video"), "cleared by the frames around its start"
    vc.tick(t_now + 60.0)  # frames again after a gap: it's over (or skipped)
    assert json.loads(vhub.latest("cutscene")) == {}, "over: cleared"
    vc.movie_started(me_pc, "Orchid_Intro", False)
    t_now = time.monotonic()
    for k in range(80):  # the frames never stopped: over at its length + 5 s
        vc.tick(t_now + k)
    assert json.loads(vhub.latest("cutscene")) == {}, "over past its length"
    col.movie_length = real_length
    col.get_pc = real_get_pc
    # An in-engine cutscene: the script's cinematic mode; elapsed counted from its start (not a Matinee's
    # Position: some started before it), its length = elapsed + the most its Matinees still play; the day /
    # night cycle's (looping) left out
    interp = ns(Name="SeqAct_Interp_3", Class=ns(Name="SeqAct_Interp"), bIsPlaying=True, bLooping=False, PlayRate=1.0,
                Position=14.0, VariableLinks=[ns(LinkedVariables=[ns(InterpLength=30.0)])])  # 14 s in already: 16 s left
    daynight = ns(Name="WillowSeqAct_DayNightCycle_0", Class=ns(Name="WillowSeqAct_DayNightCycle"), bIsPlaying=True,
                  bLooping=True, PlayRate=0.1, Position=0.5, VariableLinks=[ns(LinkedVariables=[ns(InterpLength=600.0)])])
    real_find_all = col.unrealsdk.find_all
    col.unrealsdk.find_all = lambda cls, exact=True: [daynight, interp] if cls == "SeqAct_Interp" else []
    real_weak = col.WeakPointer
    col.WeakPointer = lambda o: (lambda: o)
    shub = Hub()
    sc = col.Collector(shub)
    scene_pc = ns(bCinematicMode=True, bKismetEnabledCinematicMode=False, MyWillowPawn=ns(bViewingStatusMenu=False))
    scene_wi = ns(Pauser=None)
    sc._check_scene(scene_pc, scene_wi, 10.0)
    assert "cutscene" not in shub._channels, "a cinematic mode not from the script (after a video, a respawn)"
    scene_pc.bKismetEnabledCinematicMode = True
    sc._check_scene(scene_pc, scene_wi, 10.0)
    scene = json.loads(shub.latest("cutscene"))
    assert scene["scene"] == 1 and scene["len"] == 16.0 and abs(time.time() - scene["at"]) < 1, ("from 0, 16 s long (its Matinee's rest)", scene)
    interp.Position = 15.0
    sc._check_scene(scene_pc, scene_wi, 11.0)  # 1 s in, the Matinee moving
    # the game paused: sent as paused where it is (the page's count stopped); resumed: from there
    scene_wi.Pauser = ns(PlayerName="me")
    sc._check_scene(scene_pc, scene_wi, 11.1)
    scene = json.loads(shub.latest("cutscene"))
    assert scene.get("paused") == 1 and abs(scene["pos"] - 1.0) < 0.01 and scene["len"] == 16.0, ("paused: held at 1 s", scene)
    assert scene["name"] == "SeqAct_Interp_3", ("its Matinee's name (no comment, no sequence)", scene)
    sc._check_scene(scene_pc, scene_wi, 20.0)  # 9 s paused: not counted
    scene_wi.Pauser = None
    interp.Position = 15.2
    sc._check_scene(scene_pc, scene_wi, 20.2)
    scene = json.loads(shub.latest("cutscene"))
    assert "paused" not in scene and abs(time.time() - scene["at"] - 1.2) < 0.5, ("resumed from 1.2 s, the pause not counted", scene)
    # its Matinee stuck (not moving, the game not paused): paused too
    sc._check_scene(scene_pc, scene_wi, 21.0)
    assert json.loads(shub.latest("cutscene")).get("paused") == 1, "a Matinee not moving: paused"
    # a later, longer shot: the length grows, elapsed goes on (no jump)
    interp.Position = 16.0
    later_shot = ns(Name="SeqAct_Interp_4", Class=ns(Name="SeqAct_Interp"), bIsPlaying=True, bLooping=False, PlayRate=1.0,
               Position=0.0, VariableLinks=[ns(LinkedVariables=[ns(InterpLength=40.0)])])
    sc._interps = (sc.level_id, [lambda: interp, lambda: later_shot])
    sc._check_scene(scene_pc, scene_wi, 22.5)
    scene = json.loads(shub.latest("cutscene"))
    assert scene["len"] > 40 and "paused" not in scene, ("a longer shot: its length grown", scene)
    scene_pc.bCinematicMode = False
    sc._check_scene(scene_pc, scene_wi, 23.0)
    assert json.loads(shub.latest("cutscene")) == {}, "over: cleared"
    # the main menu: its background runs in the script's cinematic mode too - never a cutscene
    sc._level = {"map": "MenuMap"}
    scene_pc.bCinematicMode = True
    sc._check_scene(scene_pc, scene_wi, 24.0)
    assert json.loads(shub.latest("cutscene")) == {}, "the main menu's background shown as a cutscene"
    # the character creation's idle: in a level, no character in the world yet
    sc._level = {"map": "Stockade_P"}
    scene_pc.MyWillowPawn = None
    sc._check_scene(scene_pc, scene_wi, 25.0)
    assert json.loads(shub.latest("cutscene")) == {}, "the character creation's idle shown as a cutscene"
    col.unrealsdk.find_all = real_find_all
    col.WeakPointer = real_weak
    col.unrealsdk.find_all = real_find_all
    tank = ns(**{**vars(barrel), "Name": "WillowInteractiveObject_9", "_get_address": lambda: 0x501,
                 "BalanceDefinitionState": ns(BalanceDefinition=ns(DefaultDisplayName="Explosive Gas Tank"))})
    c.object_spawned(tank)  # an area activated: the hook, no scan
    chest = ns(**{**vars(barrel), "Name": "WillowInteractiveObject_10", "_get_address": lambda: 0x502,
                  "Loot": [ns(ItemAttachments=[ns(ItemPool=ns(Name="Pool_Money_1"))])],
                  "SimpleAnimState": 4, "bCanBeUsed": (1, 0),
                  "BalanceDefinitionState": ns(BalanceDefinition=ns(
                      _get_address=lambda: 0x503, DefaultDisplayName="Treasure Chest", DefaultLoot=[],
                      DefaultIncludedLootLists=[ns(Name="EpicChestRedLoot", LootData=[
                          ns(ItemAttachments=[ns(ItemPool=ns(Name="Pool_GunsAndGear"))] * 4)])]))})
    c.object_spawned(chest)
    c.tick(1001.3)
    names = [o["n"] for o in json.loads(hub.latest("objects"))["objects"]]
    assert names == ["Incendiary Barrel", "Explosive Gas Tank", "Treasure Chest"], names
    chest.bCanBeUsed = (0, 0)  # opened: use off at once (the anim state only follows)
    c.object_usability_changed(chest)  # the SetUsability hook
    c.tick(1001.35)
    looted = {o["n"]: (o.get("lootable"), o.get("looted")) for o in json.loads(hub.latest("objects"))["objects"]}
    assert looted["Treasure Chest"] == (1, 1) and looted["Incendiary Barrel"] == (None, None), looted
    contents = {o["n"]: o.get("loot") for o in json.loads(hub.latest("objects"))["objects"]}
    objs = {o["n"]: o for o in json.loads(hub.latest("objects"))["objects"]}
    chest_rec = objs["Treasure Chest"]
    assert (chest_rec["loot"], chest_rec["slots"], chest_rec["lists"]) == (["Pool_GunsAndGear"], 4, ["EpicChestRedLoot"]), chest_rec
    assert "loot" not in objs["Incendiary Barrel"], objs["Incendiary Barrel"]
    # a Vault symbol (a level challenge object: its definition's Behavior_DiscoverLevelChallengeObject): "lc", and "found"
    # once this player discovered it (their controller's GetHasUnlockedLevelChallengeObject - re-read: _check_discovered,
    # never again once found); its challenge unknown (a co-op client: AssociatedChallenge not replicated) - not called
    vault_found: set[str] = set()
    vault_calls: list[str] = []

    def vault_unlocked(io) -> bool:  # noqa: ANN001
        vault_calls.append(io.Name)
        return io.Name in vault_found

    vault_real_pc = col.get_pc
    col.get_pc = lambda **k: ns(GetHasUnlockedLevelChallengeObject=vault_unlocked)
    vault_def = ns(Name="IO_VaultRoy", StatusMenuMapInfoBoxHeader="", _get_address=lambda: 0x5A0,
                   _path_name=lambda: "GD_LevelChallenges.InteractiveObjects.IO_VaultRoy",
                   BehaviorProviderDefinition=ns(BehaviorSequences=[ns(BehaviorData2=[
                       ns(Behavior=ns(Class=ns(Name="Behavior_DiscoverLevelChallengeObject")))])]))
    vault_io = ns(**{**vars(barrel), "Name": "WillowInteractiveObject_263", "_get_address": lambda: 0x5A1,
                     "BalanceDefinitionState": None, "InteractiveObjectDefinition": vault_def,
                     "AssociatedChallenge": ns(Name="Sanctuary_VaultRoy")})
    vault_client_io = ns(**{**vars(vault_io), "Name": "WillowInteractiveObject_0", "_get_address": lambda: 0x5A2,
                            "AssociatedChallenge": None})
    c.object_spawned(vault_io)
    c.object_spawned(vault_client_io)
    vault_rec = c._object_records[(0x5A1, "WillowInteractiveObject_263")]
    vault_client_rec = c._object_records[(0x5A2, "WillowInteractiveObject_0")]
    assert (vault_rec.get("lc"), vault_rec.get("found"), vault_client_rec.get("lc"), vault_client_rec.get("found")) == (1, 0, 1, None), \
        (vault_rec, vault_client_rec)
    assert vault_calls == ["WillowInteractiveObject_263"], ("its challenge unknown: not called", vault_calls)
    assert "lc" not in objs["Treasure Chest"], "no Behavior_DiscoverLevelChallengeObject: not a level challenge object"
    vault_found.add("WillowInteractiveObject_263")  # clicked
    c._placed_loading = True  # (the client's placed ones not loaded yet: its unknown one kept)
    c._check_discovered()
    vault_shown = {o["i"]: o for o in json.loads(hub.latest("objects"))["objects"]}
    assert vault_shown[vault_rec["i"]].get("found") == 1 and "found" not in vault_shown[vault_client_rec["i"]], vault_shown
    assert list(c._undiscovered) == [(0x5A2, "WillowInteractiveObject_0")], c._undiscovered
    c._check_discovered()
    assert vault_calls == ["WillowInteractiveObject_263"] * 2, ("found: not asked again", vault_calls)
    # a co-op client's: no challenge, every number 1 - the map package's object at its position (c._placed:
    # files/challenges.py) and the controller's LevelChallengeUnlocks (Sanctuary's [55300] = group 27 << 11 | 0b100: its
    # symbol 3 found); nothing placed near: not known
    vault_client_far = ns(**{**vars(vault_client_io), "Name": "WillowInteractiveObject_7", "_get_address": lambda: 0x5A3,
                             "Location": ns(X=9000.0, Y=9000.0, Z=0.0)})
    vault_client_two = ns(**{**vars(vault_client_io), "Name": "WillowInteractiveObject_8", "_get_address": lambda: 0x5A4,
                             "Location": ns(X=6537.0, Y=-1675.0, Z=4338.0)})
    vault_client_io.Location = ns(X=11742.0, Y=5866.0, Z=3714.0)
    c.object_spawned(vault_client_far)
    c.object_spawned(vault_client_two)
    c._placed = [[11742, 5866, 3714, 3, "GD_Challenges.LevelChallenges.Sanctuary_VaultRoy"],
                 [6537, -1675, 4338, 2, "GD_Challenges.LevelChallenges.Sanctuary_VaultRoy"]]
    c._placed_loading = False
    vault_real_find = sys.modules["unrealsdk"].find_object
    sys.modules["unrealsdk"].find_object = lambda cls, path: ns(LevelChallengeObjectGroupIdx=27) \
        if (cls, path) == ("ChallengeDefinition", "GD_Challenges.LevelChallenges.Sanctuary_VaultRoy") else None
    col.get_pc = lambda **k: ns(GetHasUnlockedLevelChallengeObject=vault_unlocked, LevelChallengeUnlocks=[3 << 11 | 0b11111, 55300])
    try:
        c._check_discovered()
    finally:
        sys.modules["unrealsdk"].find_object = vault_real_find
    vault_client_found = {k[1]: (c._object_records[k] or {}).get("found") for k in
                          [(0x5A2, "WillowInteractiveObject_0"), (0x5A3, "WillowInteractiveObject_7"), (0x5A4, "WillowInteractiveObject_8")]}
    assert vault_client_found == {"WillowInteractiveObject_0": 1, "WillowInteractiveObject_7": None, "WillowInteractiveObject_8": 0}, \
        ("a client's: by its placed number in its group's bits (another group's all set)", vault_client_found)
    assert vault_calls == ["WillowInteractiveObject_263"] * 2, ("a client's: never the call", vault_calls)
    vault_left = sorted(k[1] for k in c._undiscovered)
    assert vault_left == ["WillowInteractiveObject_8"], ("found: done; nothing placed near (the placed ones loaded): never known - not re-read", c._undiscovered)
    c._placed = []
    col.get_pc = vault_real_pc
    c.object_destroyed(vault_io)
    c.object_destroyed(vault_client_io)
    c.object_destroyed(vault_client_far)
    c.object_destroyed(vault_client_two)
    # a pickup described before its item arrived (a co-op client: the pickup replicated first - "Pickup ?" for good, the
    # client seeing cash): described again (PICKUP_RETRY_EVERY) until it has its name, then kept
    late_pickup = ns(_get_address=lambda: 0x7A0, Class=ns(Name="WillowPickup"), Inventory=None, InventoryRarityLevel=0,
                     bCostsToPickUp=False)
    late_first = c._pickup_info(late_pickup)
    assert late_first.get("raw") and 0x7A0 in c._pickup_retry, ("no item yet: a guess, retried", late_first)
    assert c._pickup_info(late_pickup) is late_first, "not again before PICKUP_RETRY_EVERY"
    late_pickup.Inventory = shield
    c._pickup_retry[0x7A0] = 0.0  # (its retry due)
    late_named = c._pickup_info(late_pickup)
    assert late_named["n"] == col.item_name(shield) and not late_named.get("raw") and 0x7A0 not in c._pickup_retry, late_named
    assert c._pickup_info(late_pickup) is late_named, "described: kept"
    # its address reused by a new pickup (picked up, another dropped - a weapon thrown down): the old description forgotten
    c.pickup_spawned(late_pickup)
    assert 0x7A0 not in c._info, "a new pickup at a known address: described again"
    c._pickups.pop(0x7A0, None)
    c.object_destroyed(barrel)  # it exploded
    c.tick(1001.4)
    names = [o["n"] for o in json.loads(hub.latest("objects"))["objects"]]
    assert names == ["Explosive Gas Tank", "Treasure Chest"], names
    # Vending machines (_work/dev/tools/probes/probe_vending.txt): a machine's 30-slot stock (the items, then None), its item of the
    # day, the price the machine asks; the restock timer from WorldInfo.Game (the host) - sent when it drifts
    from helios_tracker import shops as vend_mod  # noqa: PLC0415
    vend_shop_type = enum.IntEnum("EShopType", ["SType_Weapons", "SType_Items", "SType_Health", "SType_BlackMarket"], start=0)
    vend_currency = enum.IntEnum("ECurrencyType", ["CURRENCY_Credits", "CURRENCY_Eridium"], start=0)
    vend_gun = ns(**{**vars(weapon), "Name": "WillowWeapon_27", "_get_address": lambda: 0x520})
    vend_feat = ns(**{**vars(shield), "Name": "WillowShield_14", "_get_address": lambda: 0x521})
    vend_prices = {0x520: 669, 0x521: 766, 0x522: 120, 0x523: 10}
    # shop ammo (always sold: a price list - "basics" - not an item card), by the pickups' rule (util.pickup_kind)
    vend_ammo = ns(Name="WillowUsableItem_23", _get_address=lambda: 0x523, Class=ns(Name="WillowUsableItem", SuperField=None),
                   GetShortHumanReadableName=lambda: "SMG Ammo", DefinitionData=ns(ItemDefinition=ns(
                       _get_address=lambda: 0x524, ItemName="SMG Ammo", Presentation=ns(Name="WeaponAmmo_SMG"))))
    vend_machine = ns(**{**vars(barrel), "Name": "WillowVendingMachine_3", "_get_address": lambda: 0x510,
                         "Class": ns(Name="WillowVendingMachine", SuperField=ns(Name="WillowVendingMachineBase", SuperField=None)),
                         "ShopType": vend_shop_type.SType_Weapons, "FormOfCurrency": vend_currency.CURRENCY_Credits,
                         "ShopInventory": [vend_gun, vend_ammo, None], "FeaturedItem": vend_feat,
                         "GetSellingPriceForInventory": lambda inv, pc, n: vend_prices[inv._get_address()]})
    vend_game = ns(SecondsUntilShopsReset=1169.0, ShopTimerRate=1.0)
    vend_world = ns(Game=vend_game, Outer=world_level, StreamingLevels=[])
    vend_saved = (col.ENGINE, getattr(vend_mod.unrealsdk, "find_class", None))
    col.ENGINE = ns(GetCurrentWorldInfo=lambda: vend_world)
    vend_mod.unrealsdk.find_class = lambda name: ns(ClassDefaultObject=ns(WeaponsShopTitle="Marcus Munitions"))
    vend_earl = ns(**{**vars(vend_machine), "Name": "WillowVendingMachineBlackMarket_0", "_get_address": lambda: 0x511,
                      "ShopType": vend_shop_type.SType_BlackMarket, "ShopInventory": [], "FeaturedItem": None})
    c.object_spawned(vend_machine)  # (the hook: noted as a machine; the scan does the same)
    c.object_spawned(vend_earl)  # Crazy Earl: left out of the list
    assert json.loads(hub.latest("shops"))["machines"] == [], "a stock before any machine"  # (the ticks: none yet)
    vend_empty = hub._channels["shops"][0]
    vend_mod.BUILD_SECONDS, vend_budget = -1.0, vend_mod.BUILD_SECONDS  # no time for item records this pass
    c._publish_shops(2000.0)
    assert c._shops.pending and hub._channels["shops"][0] == vend_empty and c._next_shops == 2000.0 + col.SHOPS_RETRY, (
        "a half-built stock sent")
    # still no time: the next pass builds its first record all the same - each pass gets somewhere (reading the
    # machines themselves can take a pass's time: Pity's Fall's never built one, the stock never sent)
    c._publish_shops(2000.1)
    vend_mod.BUILD_SECONDS = vend_budget
    assert not c._shops.pending, "no time, two passes: both records built, one each"
    (vend_rec,) = json.loads(hub.latest("shops"))["machines"]
    assert (vend_rec["n"], vend_rec["k"], "raw" in vend_rec, "cur" in vend_rec) == ("Marcus Munitions", "weapons", False, False), vend_rec
    # a machine's name: its map hover's first - its definition's StatusMenuMapInfoBoxHeader (the Pre-Sequel's ammo machine:
    # "Bullets Etc.", its menu title still BL2's "The Ammo Dump"); none: the menu's title (above)
    vend_hover = ns(InteractiveObjectDefinition=ns(StatusMenuMapInfoBoxHeader="Bullets Etc."))
    assert c._shops._name(vend_hover, "items") == "Bullets Etc.", "the map hover's name"
    assert c._shops._name(ns(InteractiveObjectDefinition=ns(StatusMenuMapInfoBoxHeader="")), "weapons") == "Marcus Munitions"
    # no name of the game's (BL1's machines: no map header, no shop titles): its definition's, as the map object's
    vend_mod.unrealsdk.find_class = lambda name: ns(ClassDefaultObject=ns(ItemsShopTitle=""))
    vend_nameless = ns(Class=ns(Name="WillowVendingMachine"), InteractiveObjectDefinition=ns(
        Name="InteractiveObj_VendingMachine_GrenadesAndAmmo", StatusMenuMapInfoBoxHeader=""))
    assert c._shops._named(vend_nameless, "other") == {"n": "VendingMachine GrenadesAndAmmo", "raw": 1}, c._shops._named(vend_nameless, "other")
    vend_mod.unrealsdk.find_class = lambda name: ns(ClassDefaultObject=ns(WeaponsShopTitle="Marcus Munitions"))
    assert [(it["n"], it["v"]) for it in vend_rec["items"]] == [("Unkempt Harold", 669)], vend_rec["items"]  # (the machine's price)
    assert vend_rec["basics"] == [{"n": "SMG Ammo", "k": "ammo", "v": 10}], vend_rec.get("basics")
    assert (vend_rec["feat"]["n"], vend_rec["feat"]["v"], vend_rec["feat"]["k"]) == ("Adaptive Shield", 766, "shield"), vend_rec["feat"]
    assert json.loads(hub.latest("shoptimer")) == {"level": c.level_id, "left": 1169.0, "rate": 1.0}
    vend_versions = (hub._channels["shops"][0], hub._channels["shoptimer"][0])
    vend_game.SecondsUntilShopsReset = 1159.0  # 10 s later, as counted: nothing to send
    c._publish_shops(2010.1)
    assert (hub._channels["shops"][0], hub._channels["shoptimer"][0]) == vend_versions, "sent again unchanged"
    vend_game.SecondsUntilShopsReset = 1100.0  # the page's count would be off: the timer again, not the stock
    c._publish_shops(2011.1)
    assert (hub._channels["shops"][0], hub.latest("shoptimer")) == (vend_versions[0], json.dumps(
        {"level": c.level_id, "left": 1100.0, "rate": 1.0}, separators=(",", ":"))), "a drifted timer not sent"
    # the game paused (WorldInfo.Pauser): its timer stands still - sent once, flagged; no resend while it holds
    vend_world.Pauser = ns(Name="PlayerReplicationInfo_0")
    c._publish_shops(2011.5)
    assert json.loads(hub.latest("shoptimer")) == {"level": c.level_id, "left": 1100.0, "rate": 1.0, "paused": 1}
    vend_paused_version = hub._channels["shoptimer"][0]
    c._publish_shops(2030.0)  # 18.5 s later, the game's count unchanged: the page's held too - nothing to send
    assert hub._channels["shoptimer"][0] == vend_paused_version, "a paused timer resent (the page's count went on)"
    vend_world.Pauser = None
    c._publish_shops(2031.0)  # unpaused: sent again, counting
    assert "paused" not in json.loads(hub.latest("shoptimer")) and hub._channels["shoptimer"][0] == vend_paused_version + 1
    vend_new = ns(**{**vars(vend_gun), "Name": "WillowWeapon_31", "_get_address": lambda: 0x522})
    vend_machine.ShopInventory = [vend_new, None]  # restocked: a new item, the timer back up
    vend_game.SecondsUntilShopsReset = 1200.0
    c._publish_shops(2012.1)
    (vend_rec,) = json.loads(hub.latest("shops"))["machines"]
    assert [it["v"] for it in vend_rec["items"]] == [120] and json.loads(hub.latest("shoptimer"))["left"] == 1200.0, vend_rec
    assert "basics" not in vend_rec, vend_rec  # (none left in that stock)
    assert (0x520, "WillowWeapon_27") not in c._shops._items, "a sold item's record kept"
    c.object_destroyed(vend_machine)
    c._publish_shops(2013.1)
    assert json.loads(hub.latest("shops"))["machines"] == [], "a destroyed machine still listed"
    col.ENGINE, vend_find_class = vend_saved
    if vend_find_class is None:
        del vend_mod.unrealsdk.find_class
    else:
        vend_mod.unrealsdk.find_class = vend_find_class
    print(f"  shops: {vend_rec['n']!r}, stock + item of the day with the machine's prices, the timer sent on drift / restock")
    # Loot odds (_work/dev/tools/probes/probe_loot_odds*.txt): the golden chest's configurations (Weight_* x a scale: 300 / 150 / 90 / 80 x 3
    # / 50), a pool's rarity sub-pools (common = the designer modifier x Weight_1_Common; a legendary one from stage 7),
    # a box's health weight (an AmmoDropWeight resolver x 500: its "if low on health" range)
    from helios_tracker import lootodds  # noqa: PLC0415
    def odds_data(const=0.0, scale=1.0, init=None, attr=None):  # an AttributeInitializationData
        return ns(BaseValueConstant=const, BaseValueScaleConstant=scale, InitializationDefinition=init, BaseValueAttribute=attr)
    odds_addr = iter(range(0x9000, 0x9999))
    def odds_weight(mult):  # a GD_Balance.Weighting.Weight_* (its formula: mult x 1^1 + 0)
        return ns(_get_address=lambda a=next(odds_addr): a, ValueFormula=ns(bEnabled=True, Multiplier=odds_data(mult),
                  Level=odds_data(1), Power=odds_data(1), Offset=odds_data(0)), ConditionalInitialization=ns(bEnabled=False),
                  RandomVariance=ns(bEnabled=False))
    odds_w = {n: odds_weight(m) for n, m in (("VeryCommon", 200), ("Common", 100), ("Uncommon", 10), ("Rare", 1), ("Legendary", 0.01))}
    odds_modifier = ns(_get_address=lambda: 0x9a00, Class=ns(Name="DesignerAttributeDefinition"), BaseValue=odds_data(1),
                       _path_name=lambda: "GD_Balance.Weighting.GearDrops_CommonWeightModifier")
    odds_rare_mod = ns(_get_address=lambda: 0x9a01, ValueFormula=ns(bEnabled=True, Multiplier=odds_data(0, attr=odds_modifier),
                       Level=odds_data(0, init=odds_w["Common"]), Power=odds_data(1), Offset=odds_data(0)),
                       ConditionalInitialization=ns(bEnabled=False), RandomVariance=ns(bEnabled=False))
    odds_stage7 = ns(_get_address=lambda: 0x9a02, Class=ns(Name="AttributeDefinition"),
                     ValueResolverChain=[ns(Class=ns(Name="ConstantAttributeValueResolver"), ConstantValue=7.0)])
    def odds_pool(name, entries, min_stage=None):
        return ns(Name=name, _path_name=lambda n=name: "GD_Itempools.WeaponPools." + n, BalancedItems=entries, MinGameStageRequirement=min_stage)
    odds_legendary = odds_pool("Pool_Weapons_Pistols_06_Legendary", [], odds_stage7)
    odds_pistols = odds_pool("Pool_Weapons_Pistols", [
        ns(ItmPoolDefinition=odds_pool("Pool_Weapons_Pistols_01_Common", []), InvBalanceDefinition=None, Probability=odds_data(1, init=odds_rare_mod)),
        ns(ItmPoolDefinition=odds_pool("Pool_Weapons_Pistols_02_Uncommon", []), InvBalanceDefinition=None, Probability=odds_data(1, init=odds_w["Uncommon"])),
        ns(ItmPoolDefinition=odds_legendary, InvBalanceDefinition=None, Probability=odds_data(1, init=odds_w["Legendary"]))])
    def odds_cfg(weight, pool, n=1):
        return ns(Weight=weight, ItemAttachments=[ns(ItemPool=pool)] * n)
    odds_long = odds_pool("Pool_EpicChestGolden_Weapons_LongGuns", [])
    odds_chest = lootodds.configs_odds([odds_cfg(odds_data(0, 1.5, odds_w["VeryCommon"]), odds_long, 2),
                                        odds_cfg(odds_data(0, 1.5, odds_w["Common"]), odds_pistols, 2),
                                        odds_cfg(odds_data(0, 0.9, odds_w["Common"]), odds_long),
                                        *[odds_cfg(odds_data(0, 0.8, odds_w["Common"]), odds_long)] * 3,
                                        odds_cfg(odds_data(0, 0.5, odds_w["Common"]), odds_long)], lootodds.POOLS)
    assert [round(o["p"], 1) for o in odds_chest] == [36.1, 18.1, 10.8, 9.6, 9.6, 9.6, 6.0], odds_chest
    assert odds_chest[0]["a"] == [["GD_Itempools.WeaponPools.Pool_EpicChestGolden_Weapons_LongGuns", 2]], odds_chest[0]
    odds_rows = {r["n"]: r for r in lootodds.POOLS["GD_Itempools.WeaponPools.Pool_Weapons_Pistols"]["e"]}
    assert round(odds_rows["Pool_Weapons_Pistols_01_Common"]["p"], 2) == round(100 / 110.01 * 100, 2), odds_rows  # (modifier 1 x 100)
    assert odds_rows["Pool_Weapons_Pistols_06_Legendary"]["min"] == 7 and "min" not in odds_rows["Pool_Weapons_Pistols_02_Uncommon"], odds_rows
    odds_health = ns(_get_address=lambda: 0x9a03, Class=ns(Name="AttributeDefinition"), ValueResolverChain=[ns(
        Class=ns(Name="AmmoDropWeightAttributeValueResolver"), Resource=ns(Name="Health"), AboveThresholdWeight=odds_data(0.03),
        MinBelowThresholdWeight=odds_data(0.1), MaxBelowThresholdWeight=odds_data(0.25))])
    odds_box = lootodds.configs_odds([odds_cfg(odds_data(0, 1, odds_w["VeryCommon"]), odds_long),
                                      odds_cfg(odds_data(1, 500, attr=odds_health), odds_long),
                                      odds_cfg(ns(BaseValueConstant=0, BaseValueScaleConstant=1, BaseValueAttribute=None,
                                                  InitializationDefinition=ns(_get_address=lambda: 0x9a04, ValueFormula=ns(bEnabled=False))), odds_long)],
                                     lootodds.POOLS)
    assert round(odds_box[1]["p"], 1) == round(15 / 215 * 100, 1) and odds_box[1]["c"] == "health", odds_box[1]  # usual: 0.03 x 500
    assert [round(x, 1) for x in odds_box[1]["lo"]] == [round(50 / 250 * 100, 1), round(125 / 325 * 100, 1)], odds_box[1]  # low: 0.1-0.25
    assert "p" not in odds_box[2], ("an unknown weight given a chance", odds_box[2])
    # the host's live designer attribute (_work/dev/tools/probes/probe_loot_odds3.txt: the common modifier 0.625, its base 1): every odds
    # worked out again with it - common gear 62.5, not 100
    odds_version = lootodds.version
    odds_world = ns(Game=ns(DesignerAttributes=[ns(DesignerAttributeDefinitionPathName="GD_Balance.Weighting.GearDrops_CommonWeightModifier",
                                                   Value=0.625)]))
    assert lootodds.refresh(odds_world) and lootodds.version == odds_version + 1 and not lootodds.POOLS, "a live value change kept stale odds"
    assert not lootodds.refresh(odds_world), "unchanged live values: odds forgotten anyway"
    lootodds.configs_odds([odds_cfg(odds_data(0, 1.5, odds_w["Common"]), odds_pistols)], lootodds.POOLS)
    odds_live = {r["n"]: r for r in lootodds.POOLS["GD_Itempools.WeaponPools.Pool_Weapons_Pistols"]["e"]}
    assert abs(odds_live["Pool_Weapons_Pistols_01_Common"]["p"] - 62.5 / 72.51 * 100) < 0.01, odds_live
    assert lootodds.refresh(ns(Game=None)), "a client (no game info): back to the base values"
    # a container type's odds in steps (lootodds.odds_job: the collector runs it a few ms per tick - a bandit chest's tree was
    # 70 ms at once): the same odds as at once, its pools added to POOLS only when it's done (a page never gets half a
    # tree), cached per type (cached_odds); the live values changed meanwhile: None (worked out again)
    odds_balance = ns(_get_address=lambda: 0x9b00, DefaultLoot=[odds_cfg(odds_data(0, 1.5, odds_w["Common"]), odds_pistols, 2),
                                                               odds_cfg(odds_data(0, 0.5, odds_w["Common"]), odds_long)],
                      DefaultIncludedLootLists=[])
    odds_io = ns(Loot=[])
    assert lootodds.cached_odds(odds_balance) is None and not lootodds.own_loot(odds_io, odds_balance)
    odds_steps, odds_seen_pools = lootodds.odds_job(odds_io, odds_balance), []
    while True:
        try:
            next(odds_steps)
            odds_seen_pools.append(len(lootodds.POOLS))
        except StopIteration as odds_done:
            odds_stepped = odds_done.value
            break
    assert len(odds_seen_pools) > 1 and set(odds_seen_pools) == {0}, ("in steps, POOLS untouched until done", odds_seen_pools)
    assert "GD_Itempools.WeaponPools.Pool_Weapons_Pistols" in lootodds.POOLS and lootodds.cached_odds(odds_balance) == odds_stepped
    assert lootodds.container_odds(odds_io, odds_balance) == odds_stepped, "at once: the same (cached)"
    assert lootodds.own_loot(ns(Loot=[odds_cfg(odds_data(1), odds_long)]), None), "an object's own Loot: at once, never queued"
    odds_fresh = odds_pool("Pool_Odds_Stale_Test", [  # (a tree not in POOLS yet: the job has steps to take)
        ns(ItmPoolDefinition=odds_pool("Pool_Odds_Stale_Test_A", []), InvBalanceDefinition=None, Probability=odds_data(1)),
        ns(ItmPoolDefinition=odds_pool("Pool_Odds_Stale_Test_B", []), InvBalanceDefinition=None, Probability=odds_data(1))])
    odds_stale = lootodds.odds_job(odds_io, ns(_get_address=lambda: 0x9b01, DefaultLoot=[odds_cfg(odds_data(1), odds_fresh)],
                                               DefaultIncludedLootLists=[]))
    next(odds_stale)
    lootodds.refresh(odds_world)  # (the host's modifier: a live value change, mid-job)
    try:
        while True:
            next(odds_stale)
    except StopIteration as odds_stale_done:
        assert odds_stale_done.value is None and lootodds.cached_odds(ns(_get_address=lambda: 0x9b01)) is None, "stale: dropped"
    assert lootodds.refresh(ns(Game=None))
    # a weight's condition, from the resource (D_Resources.*): health / oxygen by name, ammo by its group, another its name
    # (the Pre-Sequel's oxygen canisters read "if low on ammo" when "ammo" was the default)
    odds_conditions = [lootodds.condition_of(ns(Name=n, Outer=ns(Name=g))) for n, g in
                       (("Health", "D_Resources"), ("Oxygen", "D_Resources"), ("Ammo_Sniper_Rifle", "AmmoResources"), ("Shield", "D_Resources"))]
    assert odds_conditions == ["health", "oxygen", "ammo", "Shield"], odds_conditions
    # an item entry: the game's name for it (a usable item's ItemName, a balance's InventoryDefinition's); none: ""
    assert lootodds._item_text(ns(ItemName="Oxygen Canister")) == "Oxygen Canister"
    assert lootodds._item_text(ns(ItemName="", InventoryDefinition=ns(ItemName="Health Now!"))) == "Health Now!"
    assert lootodds._item_text(ns(InventoryDefinition=None)) == "", "a weapon's balance: no item name"
    print(f"  loot odds: the golden chest {[round(o['p']) for o in odds_chest]} %, health in a box ~{odds_box[1]['p']:.0f} % "
          f"(low on health ~{odds_box[1]['lo'][0]:.0f}-{odds_box[1]['lo'][1]:.0f} %), a legendary pool from Lv 7, the host's live common modifier")
    missions = json.loads(hub.latest("missions"))
    assert missions["tracked"] == {"n": "Ménage à Liar's Berg"}, missions
    obj_mk, giver = missions["markers"]  # the inactive objective is left out
    assert (obj_mk["k"], obj_mk["rad"], obj_mk["tracked"], obj_mk["objective"]) == (
        "objective", 2125, True, {"n": "Sécuriser la ville"}), obj_mk
    assert (giver["k"], giver["rad"], "objective" in giver, giver["by"]) == ("directive", 0, False, "703"), giver  # by: its NPC
    # The mission log: full pass (every entry, definitions cached), then the fast pass (the tracked /
    # active missions, every second) picks up progress
    def merged_log() -> dict:  # what the page builds: the definitions + the live part, by id
        defs = {m["i"]: m for m in json.loads(hub.latest("missiondefs"))["missions"]}
        live = json.loads(hub.latest("missionlog"))
        return {**live, "missions": [{**defs[m["i"]], **m} for m in live["missions"]]}
    log = merged_log()
    by_id = {m["i"]: m for m in log["missions"]}
    tracked = by_id["GD_Episode02.M_Ep2a_MoreGuns"]
    assert log["tracked"] == tracked["i"] and tracked["st"] == "Active" and tracked["plot"] == 1, log["tracked"]
    assert (tracked["p"], tracked["cur"], tracked["deps"]) == ([1, 3, 0], [1, 2], ["GD_Episode02.M_Ep2_Henchman"]), tracked
    assert [(o["n"], o["c"], o.get("opt")) for o in tracked["obj"]] == [
        ("Sécuriser la ville", 1, None), ("Tuer des bandits", 5, None), ("Bonus", 1, 1)], tracked["obj"]
    assert [by_id[k]["st"] for k in ("GD_Episode02.M_Ep2_Henchman", "GD_Z1_Side.M_Side")] == ["Complete", "NotStarted"], by_id
    assert tracked["area"] == "Southern Shelf" and "area" not in by_id["GD_Z1_Side.M_Side"], "mission area (TravelStation)"
    # where it is: its station's map, where to turn it in, and where its current step is done
    assert (tracked["map"], tracked["tin"]) == ("SouthernShelf_P", {"a": "Sanctuary", "map": "Sanctuary_P"}), tracked
    assert tracked["go"] == {"a": "Southern Shelf - Bay", "map": "SouthernShelf_P"}, ("current step's station", tracked.get("go"))
    assert "go" not in by_id["GD_Z1_Side.M_Side"] and "tin" not in by_id["GD_Z1_Side.M_Side"], "not picked up / no turn-in station"
    from helios_tracker import missions as mlog  # noqa: PLC0415

    # waiting on another mission's objective (MissionDefinition.ObjectiveDependency, EODS_Complete)
    dep_status = enum.Enum("EObjectiveDependencyStatus", ["EODS_Complete"], start=0)
    # (the objective: the tracked mission's "kill" - 5 to do, its progress from the last pass: 3, then 5)
    waiter = ns(ObjectiveDependency=ns(Objective=kill, Status=dep_status.EODS_Complete))
    kill.Outer = mission
    assert mlog._waiting_on(waiter, {}, {0x600: (1, 3, 0)}) == ("Tuer des bandits", "GD_Episode02.M_Ep2a_MoreGuns")
    assert mlog._waiting_on(waiter, {}, {0x600: (1, 5, 0)}) is None, "objective done (its count reached)"
    assert mlog._waiting_on(waiter, {"GD_Episode02.M_Ep2a_MoreGuns": "Complete"}, {}) is None, "its mission done"
    assert mlog._waiting_on(ns(ObjectiveDependency=ns(Objective=None, Status=dep_status.EODS_Complete)), {}, {}) is None
    # The area's level (_work/dev/tools/probes/probe_region.txt): the game stage of the regions this map's missions use
    tundra, train, elsewhere = (ns(_get_address=lambda a=a: a) for a in (0x6a0, 0x6a1, 0x6a2))
    here_station = ns(_get_address=lambda: 0x683, StationDisplayName="Tundra Express", StationLevelName="TundraExpress_P")
    area_log = mlog.MissionLog()
    area_log._mdefs = [ns(TravelStation=here_station, GameStageRegion=tundra), ns(TravelStation=here_station, GameStageRegion=tundra),
                       ns(TravelStation=here_station, GameStageRegion=train), ns(TravelStation=shelf, GameStageRegion=elsewhere)]
    assert area_log.map_regions("tundraexpress_p") == [tundra, train], "this map's missions' regions, once each"
    saved_log, saved_level, saved_get_pc = c._log, c._level, col.get_pc
    c._log, c._level = area_log, {"id": c.level_id, "map": "tundraexpress_p", "name": "Tundra Express"}
    stages = {0x6a0: 13, 0x6a1: -1}  # the train's region: not visited yet (-1)
    col.get_pc = lambda **k: ns(GetGameStageFromRegion=lambda r: stages[r._get_address()])
    c._update_area_level()
    one = c._level.get("lv")
    stages[0x6a1] = 15
    c._update_area_level()
    both = c._level.get("lv")
    c._log, c._level, col.get_pc = saved_log, saved_level, saved_get_pc
    assert (one, both) == ([13, 13], [13, 15]), ("the area's level: its regions' stages, unvisited ones left out", one, both)
    # A co-op client's markers (_work/dev/tools/probes/probe_client_waypoints.txt): no waypoint components - the level's
    # WillowWaypoint actors, each with WaypointInfo {LinkedObjective, ObjectiveSetRestrictions}
    step_set, other_set = ns(_get_address=lambda: 0x6b0), ns(_get_address=lambda: 0x6b1)
    saved_step = log_entries[1].ActiveObjectiveSet
    step_set.ObjectiveDefinitions = saved_step.ObjectiveDefinitions  # the tracked mission's current step: kill, extra
    log_entries[1].ActiveObjectiveSet = step_set
    for o in (secure, kill, extra):
        o.Outer = mission

    def waypoint_actor(a: int, objective: object, restrictions: list, radius: int = 0) -> object:
        w = ns(_get_address=lambda: a, WaypointInfo=ns(LinkedObjective=objective, ObjectiveSetRestrictions=restrictions),
               Location=ns(X=float(a), Y=2.0, Z=3.0), AreaRadius=radius)
        return lambda: w

    c._actors = {"waypoints": [waypoint_actor(0x6c0, kill, [step_set], 500),  # its step: shown (3 / 5)
                               waypoint_actor(0x6c1, secure, []),  # done (1 / 1), not in the step anyway
                               waypoint_actor(0x6c2, kill, [other_set]),  # another step's
                               waypoint_actor(0x6c3, extra, [])]}  # no restrictions, in the current step: shown
    client_marks = c._client_markers(tracker, mission._get_address())
    log_entries[1].ActiveObjectiveSet = saved_step
    c._actors = {}
    assert [(m["i"], m["rad"], m["tracked"], m["objective"]["n"]) for m in client_marks] == [
        ("6c0", 500, True, "Tuer des bandits"), ("6c3", 0, True, "Bonus")], client_marks
    # Quest givers from the NPCs (_work/dev/tools/probes/probe_directors.txt; a client has no directive waypoints, the host's
    # miss some): an NPC's MissionDirectives against the log - "Side job" can be picked up (its dependency
    # done), "Later job" can't (needs the active mission); an NPC with the game's own marker: skipped
    states = c._log.giver_states()
    assert states.get("GD_Z1_Side.M_Side") == "begin" and "GD_Z1_Later.M_Later" not in states, states
    giver = ns(Location=ns(X=500.0, Y=600.0, Z=700.0))
    c._givers = {0x6d0: (lambda: giver, [(later, True, True), (side, True, True)])}
    givers = c._npc_givers(mission._get_address(), set())
    has_marker = c._npc_givers(mission._get_address(), {0x6d0})
    c._givers = {}
    assert [(m["i"], m["k"], m["mission"]["n"], m["x"]) for m in givers] == [("g6d0", "directive", "Side job", 500)], givers
    assert has_marker == [], has_marker
    assert (givers[0]["mi"], givers[0]["by"]) == ("GD_Z1_Side.M_Side", "6d0"), givers  # the page links the mission / the NPC
    # several at once (an NPC / the bounty board): one marker, every mission listed - one to hand in marked
    # (the log's states stubbed: "Later job" ready to hand in; "Side job" listed once)
    c._givers = {0x6d1: (lambda: giver, [(side, True, False), (later, False, True), (side, True, True), (mission, True, True)])}
    c._log.giver_states = lambda: {"GD_Z1_Side.M_Side": "begin", "GD_Z1_Later.M_Later": "end"}
    several = c._npc_givers(None, set())
    del c._log.giver_states
    c._givers = {}
    assert [[(e["i"], e["n"], e.get("end")) for e in m["list"]] for m in several] == [
        [("GD_Z1_Side.M_Side", "Side job", None), ("GD_Z1_Later.M_Later", "Later job", 1)]], several
    assert (several[0]["mi"], several[0]["mission"]) == ("GD_Z1_Side.M_Side", {"n": "Side job"}), several
    # an object's list (the bounty board: WillowInteractiveObject.Directives, _work/dev/tools/probes/probe_bounty.txt) - the same
    board = ns(Location=ns(X=900.0, Y=0.0, Z=0.0))
    board_directive = ns(MissionDefinition=side, bBeginsMission=True, bEndsMission=False)
    c._note_giver(0x6e0, board, [board_directive])
    c._givers[0x6e0] = (lambda: board, c._givers[0x6e0][1])  # (the fake isn't weak-referenceable: its pointer by hand)
    board_marks = c._npc_givers(None, set())
    c._note_giver(0x6e0, board, [])  # no list (any other object): not a giver
    assert [(m["i"], m["mission"]["n"], m["x"]) for m in board_marks] == [("g6e0", "Side job", 900)] and not c._givers, board_marks
    assert (tracked["ml"], tracked.get("mlk")) == (3, 1), "picked up: its level, locked"
    assert (by_id["GD_Z1_Side.M_Side"]["ml"], by_id["GD_Z1_Side.M_Side"].get("mlk")) == (3, None), "not picked up: the level it would lock at"
    assert "ml" not in by_id["GD_Episode02.M_Ep2_Henchman"], "done: no level read"
    assert by_id["GD_Z1_Later.M_Later"].get("ml") == 3, "locked: its level too (the one it would lock at: a guide)"
    assert by_id["GD_Z1_Side.M_Side"].get("kick") == 1 and "kick" not in by_id["GD_Z1_Later.M_Later"], "offered flag (bHeardKickoff)"
    # the full pass in slices (a few entries per tick): nothing applied until the cycle completes
    from helios_tracker import missions as sliced  # noqa: PLC0415

    chunked = sliced.MissionLog()
    steps = 0
    while not chunked.step(tracker, lambda: [], budget=1):
        steps += 1
        assert chunked.in_cycle and not chunked.payload(1)["missions"], "applied before the cycle completed"
    assert steps == len(log_entries) - 1 and [m["st"] for m in chunked.payload(1)["missions"]] == [m["st"] for m in log["missions"]], steps
    # the definitions cached by their mission (read once): a pass doesn't read them again
    assert all(sliced._defs.get(e.MissionDef._get_address()) is not None for e in log_entries), "a definition not cached by its mission"
    # rewards per player level (_work/dev/tools/probes/probe_rewards.txt: MissionDefinition.GetExperienceReward(pc, bAlt))
    from helios_tracker import missions as mission_log  # noqa: PLC0415

    def controller(addr: int, level: int):  # noqa: ANN202
        return ns(_get_address=lambda: addr, PlayerReplicationInfo=ns(ExpLevel=level))
    for d in (henchman, mission, side, later):
        d.GetExperienceReward = lambda pc, alt: pc.PlayerReplicationInfo.ExpLevel * 100
    log_obj = mission_log.MissionLog()
    log_obj.full(tracker, [controller(1, 30), controller(2, 12), controller(3, 30)])
    rewarded = {m["i"]: m.get("rw") for m in log_obj.payload(1)["missions"]}
    assert rewarded["GD_Episode02.M_Ep2a_MoreGuns"] == {"30": {"xp": 3000}, "12": {"xp": 1200}}, rewarded
    assert rewarded["GD_Z1_Later.M_Later"] == {"30": {"xp": 3000}, "12": {"xp": 1200}}, "one step away: rewarded"
    assert rewarded["GD_Episode02.M_Ep2_Henchman"] is None, "done: no reward"
    henchman.DlcExpansion = ns(_path_name=lambda: "GD_Orchid.DLC")  # the definitions are cached: a fresh one
    mission_log._defs.clear()
    log_obj.full(tracker, [controller(1, 30)])
    dlcs = {m["i"]: m.get("dlc") for m in log_obj.defs_payload()["missions"]}
    assert dlcs["GD_Episode02.M_Ep2_Henchman"] == "GD_Orchid.DLC" and dlcs["GD_Z1_Side.M_Side"] is None, dlcs
    # BL1's mission log (_work/dev/tools/probes/probe_bl1_missions.txt): the player's own list (MissionPlaythroughData), objectives as
    # structs {ProgressMessage, ObjectiveCount}, progress Objectives[].CurrentAmount, MS_Redeemed = done, no steps (all
    # its objectives current), its story number PlotMissionNumber - MissionLog unchanged, the profile's reads
    from helios_tracker import games as mission_games  # noqa: PLC0415
    bl1_status = enum.IntEnum("EMissionStatus", ["MS_NotStarted", "MS_Active", "MS_ReadyToTurnIn", "MS_Complete", "MS_Redeemed"], start=0)

    def bl1_mission(addr: int, name: str, number: int, objectives: list) -> types.SimpleNamespace:
        return ns(_get_address=lambda: addr, _path_name=lambda: f"Z0_Missions.Missions.{name}", Name=name, MissionName=name.removeprefix("M_"),
                  PlotMissionNumber=number, bPlotCritical=True, Dependencies=[], MissionDescription="", MissionSummary="", MissionGiver="T.K. Baha",
                  GameStage=3, Objectives=[ns(ProgressMessage=text, ObjectiveCount=count, StatId="None") for text, count in objectives])
    bl1_meet = bl1_mission(0xB100, "M_MeetAl", 6, [])
    bl1_food = bl1_mission(0xB101, "M_ExterminateSkag", 7, [("Stolen Food:", 4)])
    bl1_two = bl1_mission(0xB102, "M_TwoThings", 8, [("Kill Nine-Toes", 1), ("Bandits killed:", 10)])
    bl1_entries = [ns(MissionDef=bl1_meet, Status=bl1_status.MS_Redeemed, Objectives=[]),
                   ns(MissionDef=bl1_food, Status=bl1_status.MS_ReadyToTurnIn, Objectives=[ns(StatId="None", CurrentAmount=4)]),
                   ns(MissionDef=bl1_two, Status=bl1_status.MS_Active, Objectives=[ns(StatId="None", CurrentAmount=0), ns(StatId="None", CurrentAmount=3)])]
    real_game = mission_games.GAME
    mission_games.GAME = mission_games.make_profile("BL1")
    mission_games.GAME.missions.entries = lambda tracker_obj: bl1_entries  # (the player's list: mods_base's controller, not faked here)
    try:
        bl1_log = mission_log.MissionLog()
        bl1_log.full(ns(ActiveMission=bl1_food), [])
        bl1_defs = {m["i"].rpartition(".")[2]: m for m in bl1_log.defs_payload()["missions"]}
        bl1_live = {m["i"].rpartition(".")[2]: m for m in bl1_log.payload(1)["missions"]}
    finally:
        mission_games.GAME = real_game
    assert [bl1_live[k]["st"] for k in ("M_MeetAl", "M_ExterminateSkag", "M_TwoThings")] == ["Complete", "ReadyToTurnIn", "Active"], bl1_live
    assert bl1_live["M_ExterminateSkag"]["p"] == [4] and bl1_defs["M_ExterminateSkag"]["obj"][0]["c"] == 4, (bl1_live, bl1_defs)
    assert bl1_live["M_TwoThings"]["cur"] == [0, 1] and bl1_live["M_TwoThings"]["p"] == [0, 3], ("no steps: every objective current", bl1_live)
    assert bl1_defs["M_TwoThings"]["num"] == 8 and bl1_defs["M_TwoThings"]["obj"][1]["n"] == "Bandits killed:", bl1_defs
    # BL1's objective markers (its missions part's markers): the level's waypoint actors of an active mission's target
    # definition (its first objective not done), of a ready one's turn-in definition ("end"); the others not
    def bl1_waypoint(addr: int, definition: object, x: float) -> types.SimpleNamespace:
        return ns(_get_address=lambda: addr, WaypointDefinition=definition, Location=ns(X=x, Y=0.0, Z=0.0), bHidden=True)
    wp_pearls, wp_al, wp_vendor = (ns(_get_address=lambda a=a: a) for a in (0xD1, 0xD2, 0xD3))
    bl1_food.TargetWaypointDefinition, bl1_food.TurnInWaypointDefinition = wp_pearls, wp_al
    bl1_two.TargetWaypointDefinition, bl1_two.TurnInWaypointDefinition = wp_vendor, wp_al
    bl1_meet.TargetWaypointDefinition = bl1_meet.TurnInWaypointDefinition = None
    bl1_waypoints = [bl1_waypoint(0xE1, wp_pearls, 1.0), bl1_waypoint(0xE2, wp_al, 2.0), bl1_waypoint(0xE3, wp_vendor, 3.0),
                     bl1_waypoint(0xE4, ns(_get_address=lambda: 0xD9), 4.0)]
    mission_games.GAME = mission_games.make_profile("BL1")
    mission_games.GAME.missions.entries = lambda tracker_obj: bl1_entries
    mission_games.GAME.world.map_name = lambda wi_obj: "arid_p"

    def bl1_waypoints_of(points: list, exits: list) -> dict:  # (the level's actors the collector looked up: by name)
        return {"waypoints": [lambda w=w: w for w in points], "exits": exits}

    try:
        bl1_markers = mission_games.GAME.missions.markers(bl1_waypoints_of(bl1_waypoints, []), ns(), 0xB102)
        # a mission whose target is in another area: marked on the exit leading there (its transition landmark's
        # ToMapName - Nine-Toes: Take Him Down, WP_NineToes in Arid_SkagGully_P)
        bl1_two.TargetWaypointDefinition = ns(_get_address=lambda: 0xD4, PersistentLevelName="Arid_SkagGully_P")
        bl1_gully = ns(_get_address=lambda: 0xF1, ToMapName="Arid_SkagGully_P", Location=ns(X=-22012.0, Y=44803.0, Z=1370.0))
        bl1_cave = ns(_get_address=lambda: 0xF2, ToMapName="Arid_Cave_P", Location=ns(X=-26730.0, Y=-11709.0, Z=-1122.0))
        bl1_exit_markers = mission_games.GAME.missions.markers(bl1_waypoints_of(bl1_waypoints, [lambda: bl1_gully, lambda: bl1_cave]),
                                                               ns(), 0xB102)
        # a definition's waypoints: a numbered path - the next one only, its lowest number not completed (Bone Head's
        # Theft's checkpoints: #1 done, #2 shown - the page had both); the same number twice: both (alternatives)
        bl1_two.TargetWaypointDefinition = wp_vendor
        bl1_path = [ns(**{**vars(bl1_waypoint(0xE5 + n, wp_vendor, x)), "WaypointNumber": number, "bCompleted": done})
                    for n, (x, number, done) in enumerate([(5.0, 1, True), (6.0, 2, False), (7.0, 2, False), (8.0, 3, False)])]
        bl1_path_markers = mission_games.GAME.missions.markers(bl1_waypoints_of(bl1_path, []), ns(), 0xB102)
    finally:
        mission_games.GAME = real_game
    assert [(m["x"], m["k"]) for m in bl1_exit_markers if m["k"] == "objective"] == [(-22012, "objective")], bl1_exit_markers
    assert [(m["x"], m["k"], m.get("end"), m["tracked"]) for m in bl1_markers] == [(2, "directive", 1, False), (3, "objective", None, True)], \
        ("the ready one's turn-in, the active one's target - not the pearls' (done), not another definition's", bl1_markers)
    assert bl1_markers[1]["objective"]["n"] == "Kill Nine-Toes" and bl1_markers[1]["mi"].endswith("M_TwoThings"), bl1_markers
    assert sorted(m["x"] for m in bl1_path_markers) == [6, 7], ("the next waypoint (#2, both) - not #1 (done), not #3", bl1_path_markers)
    version = hub._channels["missionlog"][0]
    c.tick(1001.5)  # nothing changed: not published again
    assert hub._channels["missionlog"][0] == version, "mission log republished with no change"
    log_entries[1].ObjectivesProgress = [1, 4, 0]  # a kill
    c.tick(1002.6)  # the next marker read (1 s): the fast pass
    tracked = next(m for m in merged_log()["missions"] if m["i"] == tracked["i"])
    assert tracked["p"] == [1, 4, 0], tracked
    assert [b["k"] for b in player["backpack"]] == ["shield"], player["backpack"]
    assert player["backpack"][0].get("wt") == "shield" and "el" not in player["backpack"][0], \
        ("a non-weapon's type icon: its card's GetZippyFrame(), lower case; no element ('None')", player["backpack"][0])
    assert player["host"] is True, "solo / listen server: the mod's player hosts"
    assert player["skills"][0]["n"] == "Sniping" and player["skills"][0]["skills"][0]["g"] == 4, player["skills"]
    assert player["skills"][0]["pts"] == 4 and not player["skills"][0].get("root"), player["skills"]
    (tier,) = player["skills"][0]["tiers"]
    assert tier["need"] == 5 and tier["cells"][0]["g"] == 4 and tier["cells"][1:] == [None, None], tier
    # a co-op client, another player: no inventory manager, their equipped gear on the pawn (_work/dev/tools/probes/probe_coop.txt)
    inspector = sys.modules["helios_tracker.inspector"]
    remote = {"local": False}
    inspector._inventory(ns(InvManager=None, Weapon=weapon, HolsteredWeaponSlots=[weapon, None],
                            EquippedItems=[shield, None, None, None]), remote)
    assert remote["inventory"] == "partial" and [i["k"] for i in remote["equipped"]] == ["weapon", "shield"], remote
    assert remote["inventoryWhy"] == "coopClient" and "backpack" not in remote, remote
    # A shield's card stats (_work/dev/tools/probes/probe_shield.txt, the Pre-Sequel's Dinky Shield - the card: 53, 16, 2.36): its
    # UIStatModifiers, labelled by their presentation's Description, rounded by its RoundingMode / FloatPrecision
    attr_rounding = enum.IntEnum("EAttributePresentationRoundingMode", ["ATTRROUNDING_None", "ATTRROUNDING_IntRound"], start=0)
    def ui_stat(label: str, total: float, rounding: int, precision: int) -> types.SimpleNamespace:
        return ns(ModifierTotal=total, AttributePresentation=ns(Description=label, RoundingMode=attr_rounding(rounding),
                                                                FloatPrecision=precision, _path_name=lambda: label))
    card_shield = ns(UIStatModifiers=[ui_stat("Capacity", 53.0588264465332, 1, 1), ui_stat("Recharge Rate", 15.70201587677002, 1, 1),
                                      ui_stat("Recharge Delay", 2.3648648262023926, 0, 2), ui_stat("Half", 16.5, 1, 1)])
    assert inspector._ui_stats(card_shield) == [["Capacity", 53, 0], ["Recharge Rate", 16, 0], ["Recharge Delay", 2.36, 2],
                                                ["Half", 17, 0]], ("the card's numbers, IntRound half up", inspector._ui_stats(card_shield))
    assert inspector._ui_stats(ns(UIStatModifiers=None)) == [], "no stats: none"
    # A weapon's card Accuracy (_work/dev/tools/probes/probe_accuracy.txt: the Pre-Sequel's shotgun, Spread 4.186 -> the card's 72.1; a
    # sniper, 0.667 -> 95.6): its spread through AttrPresent_WeaponSpread's remapping (both games' Startup.upk: 0..15
    # onto 100..0, ATTRROUNDING_Float, the class default FloatPrecision 1)
    accuracy_rounding = enum.IntEnum("EAccuracyRounding", ["ATTRROUNDING_None", "ATTRROUNDING_IntRound", "ATTRROUNDING_Float"], start=0)
    def remap_bound(value: float) -> types.SimpleNamespace:
        return ns(BaseValueConstant=value, BaseValueScaleConstant=1.0)
    accuracy_pres = ns(bValueRemappingEnabled=True, RoundingMode=accuracy_rounding.ATTRROUNDING_Float, FloatPrecision=1,
                       RemappingData=ns(InputValueMn=remap_bound(0.0), InputValueMx=remap_bound(15.0),
                                        OutputValueMn=remap_bound(100.0), OutputValueMx=remap_bound(0.0)))
    inspector._accuracy_pres[:] = [accuracy_pres]
    assert inspector._accuracy(None, 4.186046600341797, 4.186046600341797) == [72.1, 72.1, 1], "the shotgun's card: 72.1"
    assert inspector._accuracy(None, 0.6666666865348816, 0.6666666865348816) == [95.6, 95.6, 1], "the sniper's card: 95.6"
    assert inspector._accuracy(None, 4.186046600341797, 3.0) == [72.1, 80.0, 1], "with bonuses: from Spread"
    accuracy_pres.bValueRemappingEnabled = False
    assert inspector._accuracy(None, 4.0, 4.0) is None, "no remapping: no accuracy"
    inspector._accuracy_pres.clear()
    # an unset name reads "None" - not a name (the Pre-Sequel's WT_Tediore_Laser has no Typename; the others "Laser")
    assert inspector._localized(ns(PartName="", Typename="None", ItemName="", Grades=[]), 0) == "", "an unset Typename"
    assert inspector._localized(ns(PartName="", Typename="Laser"), 0) == "Laser"
    # ...its name then the game's other weapon types' of the same WeaponType (not the full-named vehicle guns)
    weapon_types = enum.IntEnum("EWeaponType", ["WT_Pistol", "WT_Laser"], start=0)
    real_find_all_types = inspector.unrealsdk.find_all
    inspector.unrealsdk.find_all = lambda name, exact=True: [
        ns(WeaponType=weapon_types.WT_Laser, Typename="Laser", bTypeNameIsFullName=False),
        ns(WeaponType=weapon_types.WT_Laser, Typename="Laser", bTypeNameIsFullName=False),
        ns(WeaponType=weapon_types.WT_Laser, Typename="Moon Buggy Light Laser", bTypeNameIsFullName=True),
        ns(WeaponType=weapon_types.WT_Laser, Typename="None", bTypeNameIsFullName=False)] if name == "WeaponTypeDefinition" else []
    inspector._type_names = None
    tediore_type = inspector._type_name(ns(WeaponType=weapon_types.WT_Laser, Typename="None"))
    assert tediore_type == "Laser", ("its WeaponType's name, from the game's others", tediore_type)
    inspector.unrealsdk.find_all, inspector._type_names = real_find_all_types, None
    # What explodes (a barrel): its definition's behaviours hold a Behavior_Explode, its element its explosion's damage type
    # (element_of); the frame: learned from a weapon's ElementalFrame ("fire" for Incendiary), else the enum's name
    saved_frames = dict(inspector._element_frames)  # (the real .cache's, loaded at import: not in these checks)
    inspector._element_frames.clear()
    barrel_damage = enum.IntEnum("EDamageType", ["DAMAGE_TYPE_Normal", "DAMAGE_TYPE_Incindiary", "DAMAGE_TYPE_Ice"], start=0)  # (the game's spelling)
    barrel_ctrl = ns(Localize=lambda section, key, package: {"Ice": "cryo", "Incendiary": "incendiary"}.get(key, "?INT?"))
    def barrel_def(addr: int, damage) -> types.SimpleNamespace:  # noqa: ANN001
        explode = ns(Class=ns(Name="Behavior_Explode"), Definition=ns(DamageTypeDef=ns(DamageType=damage,
                     HUDDamageColor=ns(R=90, G=200, B=255))))
        return ns(_get_address=lambda: addr, BehaviorProviderDefinition=ns(BehaviorSequences=[
            ns(BehaviorData2=[ns(Behavior=ns(Class=ns(Name="Behavior_Destroy"))), ns(Behavior=explode)])]))
    cryo_barrel = inspector.explosion_info(barrel_def(0xB01, barrel_damage.DAMAGE_TYPE_Ice), barrel_ctrl)
    assert cryo_barrel == {"xp": 1, "el": "ice", "et": "DAMAGE_TYPE_Ice", "eln": "cryo", "ecol": "#5ac8ff"}, cryo_barrel
    # A buff you use (a Moxxtail): activates a skill, hands none of its own loot out; Isaiah's strongbox does: a container
    def behaviours_def(addr: int, *classes: str) -> types.SimpleNamespace:
        return ns(_get_address=lambda: addr, BehaviorProviderDefinition=ns(BehaviorSequences=[
            ns(BehaviorData2=[ns(Behavior=ns(Class=ns(Name=c))) for c in classes])]))
    buff_kinds = [inspector.buff_info(behaviours_def(0xB11, "Behavior_ActivateSkill", "Behavior_SpawnItems")),
                  inspector.buff_info(behaviours_def(0xB12, "Behavior_ActivateSkill", "Behavior_AttachItems"), True),
                  inspector.buff_info(behaviours_def(0xB13, "Behavior_AttachItems"), True),
                  inspector.buff_info(behaviours_def(0xB14, "Behavior_ActivateSkill"), True),
                  inspector.buff_info(behaviours_def(0xB15, "Behavior_ActivateSkill"))]
    assert buff_kinds == [True, False, False, True, False], \
        ("a Moxxtail (no loot list: the Ammo one), Isaiah's strongbox, a chest, a shrine, a switch console", buff_kinds)
    # An elemental plant (its Allegiance the game's Allegiance_ElementalPlant): the explosives' layer, its element from a
    # beam (the Shock Cactus), else its damage areas (the Cryo Vine: WillowDamageArea objects inside its definition)
    plant_beam = ns(Class=ns(Name="Behavior_FireBeam"), DamageTypeDefinition=ns(DamageType=barrel_damage.DAMAGE_TYPE_Ice,
                    HUDDamageColor=ns(R=90, G=200, B=255)))
    cactus_def = ns(_get_address=lambda: 0xB21, Allegiance=ns(Name="Allegiance_ElementalPlant"),
                    BehaviorProviderDefinition=ns(BehaviorSequences=[ns(BehaviorData2=[ns(Behavior=plant_beam)])]))
    vine_def = ns(_get_address=lambda: 0xB22, Allegiance=ns(Name="Allegiance_ElementalPlant"), BehaviorProviderDefinition=None)
    vine_area = ns(Outer=vine_def, DamageTypeDefinition=ns(DamageType=barrel_damage.DAMAGE_TYPE_Ice, HUDDamageColor=ns(R=90, G=200, B=255)))
    real_find_all_plants = inspector.unrealsdk.find_all
    inspector.unrealsdk.find_all = lambda cls, exact=True: [vine_area] if cls == "WillowDamageArea" else []
    plant_kinds = [inspector.plant_info(cactus_def, barrel_ctrl).get("el"), inspector.plant_info(vine_def, barrel_ctrl).get("el"),
                   inspector.plant_info(ns(_get_address=lambda: 0xB23, Allegiance=ns(Name="Allegiance_ExplosiveBarrel")), barrel_ctrl)]
    inspector.unrealsdk.find_all = real_find_all_plants
    assert plant_kinds == ["ice", "ice", {}], ("a beam's element, a damage area's, a barrel isn't a plant", plant_kinds)
    assert inspector.explosion_info(ns(_get_address=lambda: 0xB02, BehaviorProviderDefinition=None), barrel_ctrl) == {}, \
        "no behaviours (the air dome generator): doesn't explode"
    fire_element = inspector.element_of(ns(DamageType=barrel_damage.DAMAGE_TYPE_Incindiary), barrel_ctrl)
    assert fire_element.get("eln") == "incendiary", ("the game's typo corrected: Incindiary -> its text's Incendiary", fire_element)
    fire_before = fire_element.get("el")
    frames_file = inspector.FRAMES_FILE
    frames_tmp = tempfile.TemporaryDirectory()
    inspector.FRAMES_FILE = Path(frames_tmp.name) / "element_frames.json"  # (not the repo's .cache)
    inspector.learn_frame("DAMAGE_TYPE_Incindiary", "fire")  # (as _item learns it from a fire weapon)
    assert json.loads(inspector.FRAMES_FILE.read_text(encoding="utf-8")) == {"DAMAGE_TYPE_Incindiary": "fire"}, "remembered"
    inspector.FRAMES_FILE = frames_file
    frames_tmp.cleanup()
    fire_after = inspector.element_of(ns(DamageType=barrel_damage.DAMAGE_TYPE_Incindiary), barrel_ctrl).get("el")
    assert (fire_before, fire_after) == ("fire", "fire"), ("the game's typo's frame, then the one learned from its items", fire_before, fire_after)
    inspector._element_frames.clear()  # (the real .cache's frames back, once these checks are done)
    inspector._element_frames.update(saved_frames)
    # an object's health: when its definition can take damage and its max is above 0
    hurt_barrel = ns(InteractiveObjectDefinition=ns(bCanTakeDirectDamage=True, bCanTakeRadiusDamage=True), MaxHealth=80.0, Health=35.5)
    assert col.Collector._health(hurt_barrel) == (35.5, 80), col.Collector._health(hurt_barrel)
    assert col.Collector._health(ns(InteractiveObjectDefinition=ns(bCanTakeDirectDamage=False, bCanTakeRadiusDamage=False),
                                    MaxHealth=80.0, Health=80.0)) is None, "can't take damage: no health"
    # killed (an exploded barrel stays, its wreck at 0 health): bHasBeenKilled, or the health down to 0
    assert col.Collector._killed(ns(bHasBeenKilled=True), {"h": 40, "m": 80})
    assert col.Collector._killed(ns(bHasBeenKilled=False), {"h": 0, "m": 80}), "0 health: killed"
    assert not col.Collector._killed(ns(bHasBeenKilled=False), {"h": 35.5, "m": 80})
    assert not col.Collector._killed(ns(bHasBeenKilled=False), {}), "no health: never killed"
    # a container's opened state: a bitmask over its animations, the "Opened" one's bit (_work/dev/tools/probes/probe_prelooted.txt)
    locker_anims = [ns(AnimName=n) for n in ("Open", "Open_Vacuum", "Opened", "Closed")]
    locker_looted = {state: col.Collector._is_looted(ns(SimpleAnimState=state, SimpleAnimInfo=locker_anims, bCanBeUsed=[0, 0]))
                     for state in (8, 14, 12, 4)}
    assert locker_looted == {8: False, 14: True, 12: True, 4: True}, ("closed / just opened / reloaded / spawned looted", locker_looted)
    assert not col.Collector._is_looted(ns(SimpleAnimState=14, SimpleAnimInfo=locker_anims, bCanBeUsed=[1, 0])), "still usable"
    print(f"  inspector: {player['n']} Lv{player['lvl']} {player['cls']}, {len(player['equipped'])} equipped,"
          f" {len(player['backpack'])} in backpack, skills {[b['n'] for b in player['skills']]};"
          f" gun '{gun['type']}' by '{gun['maker']}'; object '{obj['n']}'")
    print(f"  missions: tracked {missions['tracked']['n']!r}, markers"
          f" {[(m['k'], m['rad'], m.get('objective', {}).get('n')) for m in missions['markers']]};"
          f" log {len(log['missions'])} missions, tracked progress {tracked['p']}")
    hub.clients = 0

    # The server: page, SSE stream, image
    server = TrackerServer("127.0.0.1", 0, hub)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", "/")
        res = conn.getresponse()
        page = res.read()
        assert res.status == 200 and b"Helios Tracker" in page, res.status
        conn.request("GET", level["images"][0]["url"])
        res = conn.getresponse()
        image = res.read()
        assert res.status == 200 and len(image) == 468 * 512, (res.status, len(image))
        web = ROOT / "helios_tracker" / "web"
        web_files = sorted(p for p in web.rglob("*") if p.suffix in (".js", ".css", ".png", ".svg", ".woff2"))
        assert web / "img" / "favicon.png" in web_files, "the logo (the tab's icon)"
        assert {web / "fonts" / f"helios-h-{k}{b}.woff2" for k in ("gradient", "mono") for b in ("", "-gecko")} <= set(web_files), \
            "the title's H (base.css: the logo as a font, its COLR v1 / one-colour builds, Firefox's)"
        assert {web / "img" / "patterns" / f"{n}.svg" for n in ("shield", "health", "vehicle", "scanlines")} <= set(web_files), "the bars' pattern tiles"
        for file in web_files:  # every module / stylesheet / image, at its path under web/
            conn.request("GET", "/" + file.relative_to(web).as_posix())
            res = conn.getresponse()
            body = res.read()
            want_type = {".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml",
                         ".woff2": "font/woff2"}.get(file.suffix, "text/javascript")
            assert res.status == 200 and res.headers["Content-Type"].startswith(want_type), (file, res.status)
            assert body == file.read_bytes(), file
        for bad in ("/../server.py", "/js/../../server.py", "/web/js/main.js", "/JS/MAIN.JS", "/js/main.py"):
            conn.request("GET", bad)
            res = conn.getresponse()
            res.read()
            assert res.status == 404, (bad, res.status)
        hub.fonts = {slug: data for slug, (_n, data) in game_fonts.items()}  # the game's fonts, once extracted
        for font_path, want in (("/font/willowbody.ttf", 200), ("/font/nope.ttf", 404), ("/font/../server.py", 404)):
            conn.request("GET", font_path)
            res = conn.getresponse()
            body = res.read()
            assert res.status == want and (want != 200 or (res.headers["Content-Type"] == "font/ttf" and body == game_fonts["willowbody"][1])), (font_path, res.status)
        conn.request("GET", "/image/999/0")
        res = conn.getresponse()
        res.read()
        assert res.status == 404, res.status
        sse = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        sse.request("GET", "/events?viewers=1")  # (this PC's localhost page: it asks for the pages open - ui/viewers.js)
        res = sse.getresponse()
        assert res.headers["Content-Type"] == "text/event-stream", res.headers
        events = set()
        while len(events) < 15:
            line = res.fp.readline().decode()
            if line.startswith("event: "):
                events.add(line[7:].strip())
        # ("damage": the damage log's event channel - the level's mark in it: a new page told to catch up; no "viewers":
        # this PC's own page isn't listed)
        assert events == {"level", "state", "objects", "players", "missions", "missiondefs", "missionlog", "areas", "shops",
                          "shoptimer", "lootpools", "pickups", "pawninfo", "items", "damage"}, events
        # the pages open from other devices (ui/viewers.js counts them): a page through a tunnel is listed by its
        # forwarded address (not the tunnel's 127.0.0.1) - "" when the tunnel passes none; every page gets the list (its
        # number), only this PC's localhost page the addresses - one through a tunnel asking for them gets them blanked
        viewer_conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        viewer_conn.request("GET", "/events?viewers=1", headers={"X-Forwarded-For": "203.0.113.7, 10.0.0.1"})
        viewer_res = viewer_conn.getresponse()
        viewer_seen: dict[str, str] = {}
        viewer_event = ""
        while len(viewer_seen) < 16:
            viewer_line = viewer_res.fp.readline().decode()
            if viewer_line.startswith("event: "):
                viewer_event = viewer_line[7:].strip()
            elif viewer_line.startswith("data: "):
                viewer_seen[viewer_event] = viewer_line[6:].strip()
        assert json.loads(viewer_seen["viewers"]) == {"ips": [["", 1]]}, viewer_seen
        viewer_bare = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        viewer_bare.request("GET", "/events?viewers=1", headers={"Host": "map.example.com"})
        viewer_bare.getresponse()
        viewer_local_ips = None
        viewer_dbg = []
        while viewer_local_ips is None or len(viewer_local_ips["ips"]) < 2:
            try:
                viewer_line = res.fp.readline().decode()
            except TimeoutError:
                raise AssertionError((viewer_dbg[-12:], hub._viewers, viewer_local_ips))
            viewer_dbg.append(viewer_line[:120])
            if viewer_line == "event: viewers\n":
                viewer_local_ips = json.loads(res.fp.readline().decode()[6:])
        assert viewer_local_ips == {"ips": [["", 1], ["203.0.113.7", 1]]}, viewer_local_ips
        viewer_conn.close()
        viewer_bare.close()
        # CORS: the project's site (its /live/ page) and local pages may read, any other site not - files and the stream
        for cors_origin, cors_ok in (("https://helios-tracker.zoolsmith.com", True), ("https://zoolsmith.github.io", True), ("http://127.0.0.1:8931", True),
                                     ("http://localhost", True), ("https://evil.example", False), ("", False)):
            cors_conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
            for cors_path in ("/", "/js/main.js", "/events"):
                cors_conn.request("GET", cors_path, headers={"Origin": cors_origin} if cors_origin else {})
                cors_res = cors_conn.getresponse()
                cors_allow = cors_res.headers.get("Access-Control-Allow-Origin")
                assert cors_allow == (cors_origin if cors_ok else None), (cors_origin, cors_path, cors_allow)
                if cors_path == "/events":
                    break  # (a stream: never ends)
                cors_res.read()
            cors_conn.close()
        print(f"  server: page {len(page)} bytes + {len(web_files)} js / css / png / svg / woff2 files, image {len(image)} bytes,"
              f" SSE events {sorted(events)}, CORS for the site / local pages only")
    finally:
        server.stop()
    assert not server._thread.is_alive(), "server thread still running"

    # Translations
    import re  # noqa: PLC0415

    i18n_dir = web / "i18n"
    langs = {}
    for file in sorted(i18n_dir.glob("*.js")):
        if file.name != "index.js":
            langs[file.stem] = set(re.findall(r'^\s+"([\w.]+)":', file.read_text(encoding="utf-8"), re.M))
    assert "en" in langs and len(langs) >= 2, langs.keys()
    for code, keys in langs.items():
        assert keys == langs["en"], (code, sorted(keys ^ langs["en"]))
    listed = re.findall(r'^import (\w+) from "\./(\w+)\.js";', (i18n_dir / "index.js").read_text(encoding="utf-8"), re.M)
    assert all(a == b for a, b in listed) and {a for a, _ in listed} == set(langs), ("i18n/index.js", listed, sorted(langs))
    page_src = "\n".join(p.read_text(encoding="utf-8") for p in [web / "index.html", *(web / "js").rglob("*.js")])
    used = set(re.findall(r'data-i18n(?:-title)?="([\w.]+)"', page_src))
    used |= set(re.findall(r'\bt\("([\w.]+)"', page_src))
    used |= set(re.findall(r'(?:setStatus\("\w*", |setMessage\()"([\w.]+)"', page_src))
    used.discard("key")  # the t("key", {vars}) comment
    # t("kind." + k): a dynamic key - its prefix must at least exist
    missing = sorted(k for k in used if k not in langs["en"] and not (
        k.endswith(".") and any(e.startswith(k) for e in langs["en"])))
    assert not missing, missing
    print(f"  i18n: {sorted(langs)} with {len(langs['en'])} keys each, {len(used)} literal keys used by the page")

    # Page refreshes follow the Refresh rate setting (AGENTS.md): what changes by itself is updated from the frames
    # (a refresh...(now) at the end of draw.js' frame), never by a timer of its own - every timer in the page's code
    # is one of these, each with its reason; a new one fails here
    timer_allowed = {
        ("scheduler.js", "setTimeout"): 1,  # the frame scheduler itself: the capped rate's wait between frames
        ("settings.js", "setTimeout"): 1,  # saving the settings, debounced (no drawing)
        ("data.js", "setTimeout"): 1,  # the game gone: checking whether it's back, to reload (no drawing)
        ("data.js", "setInterval"): 1,  # the cutscene clock: no game updates reach the page while a video plays
    }
    timer_found: dict[tuple[str, str], int] = {}
    for timer_file in (web / "js").rglob("*.js"):
        for timer_call in re.findall(r"\b(setInterval|setTimeout)\s*\(", timer_file.read_text(encoding="utf-8")):
            timer_key = (timer_file.name, timer_call)
            timer_found[timer_key] = timer_found.get(timer_key, 0) + 1
    assert timer_found == timer_allowed, ("a page timer outside the Refresh rate setting - refresh it from the frames "
                                          "(AGENTS.md: Page refreshes follow the Refresh rate setting)", timer_found)
    print(f"  page timers: only the {sum(timer_allowed.values())} allowed (everything else refreshes with the frames)")

    # The page's JS: DXT decoding (against the reference decoder above) and world -> map
    node = shutil.which("node")
    if node is None:
        print("  node not found: skipping the page's JS checks")
        return
    want = hashlib.sha256(_dxt5_rgba(468, 512, image)).hexdigest()
    # Record channels (server.py Hub.publish_records): only what changed goes out - fields changed / lost, records gone,
    # the order, the channel's own fields; a page behind gets what it missed at once, a new one (or one too far behind)
    # everything. The page's merge (data.js keyed) runs on these very messages below, against the Hub's snapshot.
    from helios_tracker import server as delta_server  # noqa: PLC0415
    delta_hub = delta_server.Hub()
    delta_a, delta_b, delta_c = {"i": "a", "n": 1, "raw": 1}, {"i": "b", "n": 2, "gear": [1, 2]}, {"i": "c", "n": 3}
    delta_steps = [([delta_a, delta_b], {"level": 1}), ([{"i": "a", "n": 5}, delta_b], {"level": 1}), ([delta_b], {"level": 1}),
                   ([delta_b, delta_c], {"level": 1}), ([delta_c, delta_b], {"level": 1}), ([delta_c, {"i": "b", "n": 2}], {"level": 2})]
    delta_live, delta_msgs = [], []  # a page that follows each version / everything each one sent
    for delta_n, (delta_recs, delta_meta) in enumerate(delta_steps):
        assert delta_hub.publish_records("objs", "objects", delta_recs, delta_meta), ("a change: a new version", delta_n)
        delta_msgs.append(json.loads(delta_hub._channels["objs"][1]))
        delta_live.append(delta_hub._records["objs"].since(None if delta_n == 0 else delta_n))
    assert not delta_hub.publish_records("objs", "objects", delta_steps[-1][0], {"level": 2}), "nothing changed: nothing sent"
    assert delta_msgs[1]["set"] == [{"i": "a", "n": 5, "-": ["raw"]}], ("changed fields, lost ones", delta_msgs[1])
    assert delta_msgs[2]["del"] == ["a"] and delta_msgs[2]["set"] == [] and "o" not in delta_msgs[2], ("gone", delta_msgs[2])
    assert delta_msgs[3]["set"] == [delta_c] and "o" not in delta_msgs[3], ("added at the end: no order", delta_msgs[3])
    assert delta_msgs[4]["o"] == ["c", "b"] and delta_msgs[4]["set"] == [], ("the order changed", delta_msgs[4])
    assert delta_msgs[5]["m"] == {"level": 2} and delta_msgs[5]["set"] == [{"i": "b", "-": ["gear"]}], delta_msgs[5]  # (a flag gone: gone on the page)
    delta_behind = json.loads(delta_hub._records["objs"].since(2))  # (missed versions 3 to 6: a gone "a" too, from 2)
    assert delta_behind["rep"] == 1 and delta_behind["b"] == 2 and delta_behind["o"] == ["c", "b"], delta_behind
    assert json.loads(delta_hub._records["objs"].since(None)).get("full") == 1, "a new page: everything"
    # rows ([id, ...]: the state's pawns) and a stamp: the time goes out with a change, never makes one
    assert delta_hub.publish_records("rows", "pawns", [["p1", 1, 2, 3], ["p2", 4, 5, 6]], {"level": 1}, {"t": 1.0})
    assert not delta_hub.publish_records("rows", "pawns", [["p1", 1, 2, 3], ["p2", 4, 5, 6]], {"level": 1}, {"t": 1.1}), "the stamp alone"
    assert delta_hub.publish_records("rows", "pawns", [["p1", 1, 2, 4], ["p2", 4, 5, 6]], {"level": 1}, {"t": 1.2})
    delta_row = json.loads(delta_hub._channels["rows"][1])
    assert delta_row["set"] == [["p1", 1, 2, 4]] and delta_row["m"] == {"level": 1, "t": 1.2}, ("only the pawn that moved", delta_row)
    # a record changed in place (the collector's container "looted": the same dict published again) - still a change
    delta_inplace = {"i": "box", "lootable": 1}
    delta_hub.publish_records("inplace", "objects", [delta_inplace])
    delta_inplace["looted"] = 1
    assert delta_hub.publish_records("inplace", "objects", [delta_inplace]), "changed in place: missed"
    assert json.loads(delta_hub._channels["inplace"][1])["set"] == [{"i": "box", "looted": 1}], delta_hub._channels["inplace"][1]
    # too far behind (past the history): everything
    delta_server.HISTORY, delta_history = 2, delta_server.HISTORY
    for delta_n in range(4):
        delta_hub.publish_records("short", "objects", [{"i": "x", "n": delta_n}])
    delta_server.HISTORY = delta_history
    assert json.loads(delta_hub._records["short"].since(1)).get("full") == 1, "too far behind: everything"
    # deleted with nothing reordered after (an "o" rebuilds the list: it would hide a missed deletion)
    delta_hub.publish_records("gone", "objects", [{"i": "x"}, {"i": "y"}, {"i": "z"}])
    delta_gone_first = delta_hub._records["gone"].since(None)
    delta_hub.publish_records("gone", "objects", [{"i": "x"}, {"i": "z"}])
    delta_gone_step = delta_hub._records["gone"].since(1)
    delta_hub.publish_records("gone", "objects", [{"i": "x"}])
    delta_gone_last = delta_hub._records["gone"].since(2)
    delta_scenarios = [
        {"list": "objects", "messages": [json.loads(m) for m in delta_live]},  # following every version
        {"list": "objects", "messages": [json.loads(delta_live[0]), json.loads(delta_hub._records["objs"].since(1))]},  # behind
        {"list": "objects", "messages": [delta_msgs[-1]]},  # joined late with no full one: out of step
        {"list": "pawns", "messages": [json.loads(delta_hub._records["rows"].since(None))]},
        {"list": "objects", "messages": [json.loads(m) for m in (delta_gone_first, delta_gone_step, delta_gone_last)]},
        {"list": "objects", "messages": [json.loads(delta_gone_first), json.loads(delta_hub._records["gone"].since(1))]},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "img.bin").write_bytes(image)
        (Path(tmp) / "records.json").write_text(json.dumps(delta_scenarios), encoding="utf-8")
        (Path(tmp) / "test.mjs").write_text(PAGE_TEST_JS, encoding="utf-8")
        out = subprocess.run([node, str(Path(tmp) / "test.mjs"), str(web), str(Path(tmp) / "img.bin"), str(Path(tmp) / "records.json")],
                             capture_output=True, text=True, encoding="utf-8", check=False)
    assert out.returncode == 0, out.stderr
    js = json.loads(out.stdout)
    assert len(js["modules"]) == len([p for p in web_files if p.suffix == ".js"]), js["modules"]
    assert js["sha"] == want, "the page's DXT5 decode differs from the reference decoder"
    assert js["err"] < 0.1, js
    assert js["back"] < 1e-6, js
    assert abs(js["right"] - 3.141592653589793 / 2) < 1e-9, js
    nbsp = "\u00a0"
    assert js["raw"] == [f"Bullymong Pile{nbsp}?", f"AI Pawn{nbsp}?", f"Fire Barrel02{nbsp}?",
                         f"Interactive Object{nbsp}?", f"Willowtree{nbsp}?", "Zer0"], js["raw"]
    mig = js["migrated"]
    assert mig["layers"]["enemy"] == {"on": False, "names": True, "nameSize": 100, "floors": "show", "size": 100, "range": 0}, mig["layers"]
    assert not mig["layers"]["loot.rare"]["on"] and not mig["layers"]["pickup.ammo"]["on"], "old Loot toggle not carried over"
    assert not {"gear", "pickups", "containers"} & set(mig["layers"]), "a folder has no settings"
    assert js["lootLayers"] == ["loot.common", "loot.legendary", "loot.pearl", "loot.pearl", "loot.misc", "loot.misc",
                                "pickup.other", "pickup.cash", "pickup.ammo", "pickup.health", "pickup.other",
                                "loot.uncommon", "pickup.eridium"], js["lootLayers"]
    assert js["freeRects"] == [
        {"x": 0, "y": 0, "w": 1600, "h": 900},  # nothing open: the whole window
        {"x": 268, "y": 0, "w": 1332, "h": 900},  # the panel: right of it
        {"x": 268, "y": 0, "w": 940, "h": 900},  # both: between them
        {"x": 0, "y": 60, "w": 1208, "h": 840},  # a collapsed panel: below it, left of the inspector
    ], js["freeRects"]
    assert js["gameRarity"] == [["legendary", "#ffb400"], ["legendary", "#ffb400"], ["seraph", "#ff9ab8"],
                                ["unknown", "#9132c8"], "loot.legendary"], js["gameRarity"]
    game_out = js["gameOut"]
    assert game_out["gameNone"] == ["enemy", "pickup.eridium", "vaultsymbol", "buff", "slots", "pickup.mission"], game_out["gameNone"]
    assert game_out["gameSwitch"] == [True, False], ("the same features in another order: no change", game_out["gameSwitch"])
    assert game_out["gameTps"] == {"shown": ["loot.glitch", "oxygen", "pickup.oxygen", "jumppad", "area", "fog", "enemy",
                                             "pickup.eridium", "vaultsymbol", "buff", "slots", "pickup.mission"],
                                   "glitch": "glitch", "etech": "loot.legendary"}, game_out["gameTps"]
    # (BL1: no eridium, vault symbols, buffs, slot machines - game.js noLayers; its mission items: bMissionItem)
    assert game_out["gameBl1"][:-2] == ["loot.pearl", "enemy", "pickup.mission", 2, 0, "common", "common", True, False,
                                        ["jakobs", "", "", "", ""]], \
        ("BL1: no discovery areas, its pearlescent (500) but no other BL2 / TPS tiers; its treasure chest big; rarity 0 common",
         game_out["gameBl1"])
    assert game_out["gameBl1"][-2] == "station" and game_out["gameBl1"][-1] != "station", ("BL1's New-U: a station by its class",
                                                                                          game_out["gameBl1"][-2:])
    assert game_out["gameBl2"] == {"shown": ["loot.pearl", "loot.etech", "area", "fog", "enemy", "pickup.eridium", "vaultsymbol", "buff", "slots", "pickup.mission"], "seraph": "seraph",
                                   "etech": "loot.etech"}, game_out["gameBl2"]
    assert mig["layers"]["player"] == {"names": True, "nameSize": 100, "floors": "show", "size": 100}, mig["layers"]["player"]
    assert mig["view"]["zoom"] == 2.5 and mig["view"]["motion"] == 0, mig["view"]
    assert mig["ui"]["lang"] == "fr" and mig["ui"]["inspectorTab"] == "skills", mig["ui"]
    chk = js["checked"]
    assert chk["enemy"] == {"on": True, "names": False, "nameSize": 100, "floors": "dim", "size": 200, "range": 0}, chk
    assert chk["view"]["follow"] is False and chk["view"]["motion"] == 15 and chk["openLayers"] == ["loot"], chk
    assert chk["drawer"] == {"k": "mission", "id": "M_Plan"} and chk["badDrawer"] == {}, chk  # restored on a refresh
    assert not js["unknownSettings"], js["unknownSettings"]
    dmg_page = js["damageOut"]
    dmg_client_page = dmg_page["client"]
    assert dmg_client_page["life"] == [[1, 30], [4, 70]] and dmg_client_page["name"] == "Unattributed" and (
        dmg_client_page["line"]), ("a client's unattributed loss: in the victim's life, named", dmg_client_page)
    assert dmg_page["urls"] == ["/damage?since=0", "/damage?since=3", "/damage?since=0"], dmg_page["urls"]
    dmg_first = dmg_page["first"]
    assert dmg_first["times"] == [1200, 150, 100] and dmg_first["count"] == 3, ("in time order, q2 not twice", dmg_first)
    assert dmg_first["events"] == [["fx+", 1]], ("the effect linked to its batch's hit: the second hit's serial", dmg_first)
    assert dmg_first["dealt"] == [20, 3] and dmg_first["firstSecond"] == [10, 3], ("a player's per-second totals", dmg_first)
    assert "Rakk" in dmg_first["lines"] and dmg_first["lines"].count('class="dmrow') == 3, dmg_first["lines"]
    dmg_summary = dmg_first["summary"]
    assert dmg_summary.count('class="dmsum"') == 1 and ">Me<" in dmg_summary and ">Rakk<" not in dmg_summary, (
        "the summary: the players only (the user) - Rakk's hit on Me left out", dmg_summary)
    assert 'class="dmsum"' not in dmg_first["quiet"], ("nothing in the last minute: no line", dmg_first["quiet"])
    assert dmg_page["selfSummary"].count('class="dmsum"') == 1 and ">500<" not in dmg_page["selfSummary"], (
        "one's own damage on oneself: not dealt", dmg_page["selfSummary"])
    assert dmg_first["lines"].count('class="sw"><svg') == 3 and '"dma me"><span class="sw"' not in dmg_first["lines"], (
        "each name with its map marker - not a player's (the user: their name is enough)", dmg_first["lines"])
    assert dmg_first["searched"].count('class="dmrow') == 1 and "dmtag crit" in dmg_first["searched"], dmg_first["searched"]
    assert dmg_first["windowed"].count('class="dmrow') == 1 and ">3<" in dmg_first["windowed"], dmg_first["windowed"]
    dmg_recap = dmg_first["recap"]
    assert dmg_recap.count('class="dmcard') == 1 and ">Rakk<" in dmg_recap and 'data-dmrecap="1"' in dmg_recap, (
        "the recap: a card per enemy (none for a player - their tab), the search filtering the hits", dmg_recap)
    assert ">20<" in dmg_recap and ">2 hits<" in dmg_recap and dmg_recap.count('class="dmsrow kill"') == 1, (
        "Rakk: took 20 - Me's two Gun hits one row, its killing blow marked", dmg_recap)
    assert 'class="dmseg k0"' in dmg_recap and "--c:var(--dm-p1)" in dmg_recap, ("its bar: Me's hits, Me's colour", dmg_recap)
    assert dmg_page["colors"] == ["var(--dm-p2)", "var(--dm-p1)", "var(--dm-p1)", "var(--dm-p3)", "var(--dm-other)"], (
        "the players' colours by their game number (the user: both blue, each on their own page)", dmg_page["colors"])
    rejoin = dmg_page["rejoin"]
    assert rejoin["players"] == [1, 2] and not rejoin["has6"] and rejoin["event"] == [2], (
        "a player reconnected (a new id, the same name): one player, their events under their first id", rejoin)
    assert sorted(rejoin["parts"]) == [[1, 7.5], [2, 57.5]] and rejoin["totals"] == [50, 0], (
        "their hits and slag share under their first id (a slagger once)", rejoin)
    assert rejoin["bob"]["o"] == 257 and rejoin["bob"]["m"] == 77 and len(set(rejoin["color"])) == 1, (
        "their colour kept (their first number), their map link the new pawn's", rejoin)
    dmg_order = dmg_page["order"]
    dmg_names = [n for n in ("Boss", "Psycho") if f">{n}<" in dmg_order["order"]]
    assert sorted(dmg_names, key=lambda n: dmg_order["order"].index(f">{n}<")) == ["Boss", "Psycho"], (
        "the biggest pool first (the user)", dmg_order["order"])
    assert dmg_order["order"].count('class="dmcard') == 2, ("no card for a player", dmg_order["order"])
    assert "width:100.0%" in dmg_order["order"] and "width:4.0%" in dmg_order["order"], (
        "a bar as wide as its pool against the biggest - never under 4 %", dmg_order["order"])
    assert dmg_order["kept"].index(">Boss<") < dmg_order["kept"].index(">Psycho<"), "the pool kept once off the map"
    dmg_open = dmg_order["order"]
    assert dmg_open.count("dmpinned") == 1 and dmg_open.index(">Still going<") < dmg_open.index(">1,000<"), (
        "an effect still going on: its ticks on top", dmg_open)
    assert "+ 2 more (2)" in dmg_open and ">Gun<" not in dmg_open, ("the small rows folded; no weapon names (the user)", dmg_open)
    assert dmg_order["more"].count('class="dmsrow') - dmg_open.count('class="dmsrow') == 2 and ">Show less<" in dmg_order["more"], (
        "...and shown")
    assert 'background:#ff6600' in dmg_open.split(">Psycho<")[1].split("dmbarbox")[0], (
        "the card's line: the element of the effect going on it", dmg_open)
    dmg_me = dmg_order["me"]
    assert ">1,011<" in dmg_me and ">Gun<" in dmg_me and dmg_me.index(">1,000<") < dmg_me.index(">Pebble<"), (
        "a player's tab: their damage dealt, a row per weapon - the biggest first", dmg_me)
    dmg_slag = dmg_page["slag"]
    assert dmg_slag["life"] == [[1, 250, 0, 0], [4, 0, 0, 150]] and dmg_slag["total"] == 400, (
        "slag's share the slagger's; the kill's overkill out of the contribution", dmg_slag)
    assert dmg_slag["maxHit"] == 500 and dmg_slag["heat"] == 850 and dmg_slag["dealt"] == [850, 0], (
        "a heal in no damage total; the overkill in the damage dealt", dmg_slag)
    assert dmg_slag["me"] == [850, 300, 0, 1, 0, 0] and dmg_slag["friend"] == [0, 150, 150, 0, 588, 0], (
        "the players: dealt, contribution, slag brought, kills, healing given, taken", dmg_slag)
    assert dmg_slag["live"] == [[5, True, 1], [6, False, 1]] and dmg_slag["later"] == [6], (
        "Realtime: the dead one kept a while (filled), then gone; the score's order", dmg_slag)
    assert dmg_slag["heals"] == [[4, 1, 588]] and dmg_slag["healsGone"] == 0, (
        "Realtime's Healing card: the one healed, by whom, how much - gone once the heals are older than 30 s", dmg_slag)
    assert dmg_slag["recapHeals"] == [[[4, 1, 588, 1]], [[4, 1, 588, 1]]] and 'dmamt heal">588<' in dmg_slag["recapHealHtml"], (
        "the Recap: a heal in the healer's tab and in the healed one's", dmg_slag["recapHeals"])
    assert 'dmamt heal' in dmg_slag["lines"] and ">heal<" in dmg_slag["lines"], ("a heal's line", dmg_slag["lines"])
    assert dmg_slag["summary"].count('class="dmsum"') == 1, ("the summary: a heal isn't damage dealt", dmg_slag["summary"])
    assert dmg_first["amounts"] == ["4.3", "99,999", "130.4K", "1.2M"], (
        "amounts in full up to 99,999, short from 100,000 (the user)", dmg_first["amounts"])
    assert dmg_first["amountWidths"] == ["6ch", "6ch"], "the column never narrower than before (99,999 > 130.4K)"
    assert dmg_first["maxHit"] == 10, ("the biggest hit kept for the column's width", dmg_first["maxHit"])
    assert dmg_page["gap"] == {"count": 4, "events": ["fx+", "dead"]}, ("a gap: the history asked again", dmg_page["gap"])
    assert dmg_page["expired"] == {"count": 0, "events": 0}, dmg_page["expired"]
    assert dmg_page["second"] == {"sid": "s2", "t0": 9000, "count": 1, "name": "Me again", "rakk": False}, dmg_page["second"]
    print("  damage log page: a catch-up with the stream waiting, a gap refetched, time order, a hit's events, totals, "
          "expiry, a new session")
    found_things = js["foundThings"]
    assert found_things == {"marcus": ["m1:0", "p1:50", "o1:500"], "accents": ["p1:-"], "two": ["o1:-"], "raw": ["o2:-"],
                            "none": [], "noAt": ["o1:-", "p1:-", "m1:-"]}, ("the Layers tab's search", found_things)
    missing = sorted(k for k in js["i18nKeys"] if k not in langs["en"])
    assert not missing, ("layer panel keys missing from the catalogs", missing)
    mis = js["missions"]
    assert mis["story"] == ["a:done", "-s1:available", "--s2:locked", "-s3:unknown", "-w:locked", "b:active", "c:locked"], mis["story"]
    assert mis["other"] == ["o:done", "x:ready", "r:ready", "f:other"], mis["other"]
    assert mis["counts"] == {"done": 2, "active": 1, "ready": 2, "available": 1, "unknown": 1, "locked": 3, "other": 1}, mis["counts"]
    assert mis["objectives"] == ["done", "current", "current"], mis["objectives"]
    assert mis["areas"] == ["Shelf:b", "Sanctuary:da", ":c"], mis["areas"]
    assert mis["search"] == ["a:done", "b:locked,a:done", "b:locked", "", ""], mis["search"]
    assert mis["difficulty"] == ["impossible", "tough", "normal", "normal", "trivial", None, None], mis["difficulty"]
    assert mis["finish"] == "f4:7,f1:5,f2:1", mis["finish"]
    # its objective current (to do) / later step / done / mission not started; gives: not started / done; unknown mission
    assert mis["items"] == [True, False, False, False, True, False, True, False, False, True], mis["items"]  # (a locked mission's item: not wanted; ready to turn in: the one not chosen not either)
    assert mis["itemsLater"] == [False, True, False, True, False, False, False, True, False], mis["itemsLater"]  # (later: pending, not picked up, locked)
    assert mis["notYetWhy"] == [{"why": "locked", "needs": ["act"]}, {"why": "notPicked"}, {"why": "step"}, None], mis["notYetWhy"]
    assert mis["statsOut"] == ["Gun Damage: +6\u202f%", "Reload Speed: +8\u202f%", "Shield Recharge Delay: -12\u202f%",
                               "Regenerates 0.4\u202f% of your Max Health / sec.", "Turret Duration: +2 seconds",
                               "Cooldown: 42 seconds"], ("a skill's stats, the game's way", mis["statsOut"])
    assert mis["shotCostOut"] == "Consumes 2 ammo per shot.", ("the shot cost line, its weapon's value", mis["shotCostOut"])
    assert mis["bonusOut"] == ["Gun Damage: +19\u202f%", "Melee Damage: +6\u202f%"], ("the bonuses, added up", mis["bonusOut"])
    lk = mis["lookOut"]  # the see-through settings: 100 % by default, clamped to 0-100, the colour with its alpha
    assert (lk["lookDefault"], lk["lookClamped"], lk["rgba"]) == ({"bg": 100, "map": 100, "panel": 90, "ui": 100, "marker": 100},
                                                                   {"bg": 100, "map": 0, "panel": 20, "ui": 200, "marker": 50}, "rgba(11, 17, 22, 0.4)"), lk
    assert mis["variantWords"] == ["OZ KITS", "3 moonstones", "WEAPONS", "RELICS"], ("the Pre-Sequel's words", mis["variantWords"])
    assert mis["stepOrder"] == ("Throw breaker:current,Power up jump pad:current,Use jump pad:done,Kill Deadlift:current,"
                                "Pick up digistruct key:current"), ("the step's own order, in its slots", mis["stepOrder"])
    assert mis["healthShown"] == "107,107,100,100", ("health rounded down, as the game's HUD; the max the same", mis["healthShown"])
    assert mis["vaultCat"] == "vaultsymbol,station,container,oxygen,oxygen,oxygen,jumppad,npc,chest,buff,slots,chest,container", \
        ("a vault symbol: its own layer; Catch-A-Ride: a station; anything with loot a container (the Pre-Sequel's"
         " Hyperion ammo crate: no container word in its name; Dragon Keep's urn: its list, not its relic pool)", mis["vaultCat"])
    delta_want = json.loads(delta_hub.latest("objs"))
    delta_gone_want = {"objects": [{"i": "x"}]}
    assert mis["deltaOut"] == [delta_want, delta_want, None, json.loads(delta_hub.latest("rows")), delta_gone_want,
                               delta_gone_want], \
        ("the page's merge of the Hub's messages: the Hub's records", mis["deltaOut"], delta_want)
    assert mis["rowsOut"] == [{"i": "a", "x": 1, "y": 2, "z": 3, "h": 100, "hf": 1, "s": 50, "sf": 1},
                              {"i": "b", "x": 1, "y": 2, "z": 3, "h": 40.5, "s": 10, "r": 5},
                              {"i": "c", "x": 1, "y": 2, "z": 3, "rs": 2}], ("the state's compact rows", mis["rowsOut"])
    assert mis["lootDetailRenders"] == 2, ("an open loot panel: drawn, not again unchanged, again with its card", mis["lootDetailRenders"])
    assert mis["hitPicks"] == ["chest", "onChest", "loot"], ("the click picks what's under the pointer first", mis["hitPicks"])
    fb = mis["fallback"]  # a reward not known for the player's level: the local player's level's, else any
    assert fb["own"] == {"xp": 900} and fb["toLocal"] == {"xp": 1100, "from": 15} and fb["toAny"] == {"xp": 900, "from": 12} and fb["none"] is None, fb
    w = mis["where"]  # where to go: the step's station (active), the turn-in one (ready), else its own
    assert (w["active"]["why"], w["active"]["a"], w["ready"]["a"], w["available"]["why"]) == ("step", "Bay", "Southern Shelf", "home"), w
    assert (w["readyNoTin"]["why"], w["readyNoTin"]["a"], w["activeNoGo"], w["none"]) == ("turnin", "Sanctuary", None, None), w
    assert w["here"] is True and w["notHere"] is False, ("here: the map names compared, any case", w)
    # "via": a map without fast travel, looked up by its map in any case; a map with a station / no map / no table: none
    assert w["via"] == {"v": ["The Fridge"], "n": 1} and w["viaNone"] == [None, None, None], (w["via"], w["viaNone"])
    assert mis["tooHigh"] == {"rows": ["ok", "t2", "okKid"], "n": 3, "lv": 11, "total": 160}, mis["tooHigh"]  # dlcKid: its parent's Lv 30
    best = mis["best"]  # u counts its alternative reward (2000 XP); l2 (two steps away) and d (done) are out; e: no reward known
    assert (best["xp"], best["cash"], best["effort"]) == ("ual3vl1ery", "vual1l3ery", "vual3l1ery"), best
    assert best["after"] == ["a"] and best["total"] == 12600 and best["otherLevel"] == 0, best
    me_info, down_info, gone_info = mis["infoHtml"]
    # (a number and its unit: a no-break space between them - never on two lines)
    for want in ("Alive", "Shield", "60 / 100", "Level 30", "500 / 1,000", "Gunzerking", "Active · 12\u202fs", "Locked and Loaded - active", "4\u202fs", "Melee skill", "8\u202fs"):
        assert want in me_info, (want, me_info)
    assert "Crippled" in down_info and "Not known here" in down_info, down_info
    assert "Not in this area" in gone_info, gone_info
    assert mis["gameText"] == ["Go to Sanctuary.<br>Find Roland &amp; win<br>x", "Line one. Line two here", "The Temple of Unwarranted Self Importance"], mis["gameText"]
    print(f"  page JS: {len(js['modules'])} modules import under Node, DXT5 decode matches,"
          f" world->map within {js['err']:.3f} px of the probe samples")


def check_frames() -> None:
    """Frame times (frames.py): a spike - over twice the usual frame and 10 ms past it - classed by what filled it: our
    hooks (ours), the server's threads working through it (server: the GIL), the canary late (gil: Python held it
    elsewhere), or none (game); a gap (a loading screen) isn't a frame; a hook inside another counts once."""
    import time  # noqa: PLC0415

    from helios_tracker.frames import Frames  # noqa: PLC0415

    frame_clock = Frames(enabled=True)
    frame_at = 100.0
    for _ in range(60):  # a steady 60 fps: the usual frame
        frame_clock.frame(frame_at)
        frame_at += 1 / 60
    assert abs(frame_clock.usual - 1000 / 60) < 0.1 and not frame_clock._spikes, "steady frames: no spike"

    def stalled(ms: float, ours_ms: float = 0.0, server_ms: float = 0.0, late_ms: float = 0.0) -> str:
        nonlocal frame_at
        frame_clock.frame(frame_at)  # (the frame starts)
        if ours_ms:
            frame_clock._ours += ours_ms / 1000
        if server_ms:
            frame_clock.server_work("request", server_ms / 1000)
        if late_ms:
            frame_clock.late(late_ms / 1000)
        frame_at += ms / 1000
        frame_clock.frame(frame_at)  # (the next one: this one measured)
        return frame_clock._spikes[-1]["kind"]

    assert stalled(80, ours_ms=40) == "ours", "our hooks took most of it"
    assert stalled(80, server_ms=30) == "server", "the server's threads worked through it (the GIL)"
    assert stalled(80, late_ms=60) == "gil", "the canary late: Python held the GIL elsewhere"
    assert stalled(120) == "game", "none: the GIL free - not Python"
    spikes_before = len(frame_clock._spikes)
    frame_clock.frame(frame_at)
    frame_at += 0.020  # 20 ms: not twice the usual 16.7
    frame_clock.frame(frame_at)
    assert len(frame_clock._spikes) == spikes_before, "a slightly long frame isn't a spike"
    frame_at += 5.0  # a loading screen: a gap, not a frame
    frame_clock.frame(frame_at)
    assert frame_clock._gaps == 1 and len(frame_clock._spikes) == spikes_before
    with frame_clock.ours():
        with frame_clock.ours():  # (a hook of ours inside another, through the game)
            pass
    assert frame_clock._depth == 0 and frame_clock._ours < 0.01, "nested hooks: the outer one counts"
    frame_clock.task("scan objects", 40.0)
    frame_clock.task("tiny", 0.1)
    assert frame_clock._tasks == [("scan objects", 40.0)], "only the tasks worth naming"
    frame_summary = frame_clock.summary()
    assert ("4 spikes: ours 1 (1 > 50 ms, 0 > 100 ms" in frame_summary and "gil 1 (" in frame_summary
            and "game 1 (1 > 50 ms, 1 > 100 ms" in frame_summary and "1 request" in frame_summary), frame_summary
    frame_clock.start_canary()  # (a real thread: wakes, says how late, stops)
    time.sleep(0.05)
    frame_clock.stop_canary()
    assert frame_clock._canary is None
    frames_off = Frames(enabled=False)  # (a .sdkmod: paths.DIAGNOSTICS off) - nothing measured, no canary
    frames_off.start_canary()
    frames_off.frame(1.0)
    with frames_off.ours():
        frames_off.task("scan objects", 40.0)
    frames_off.server_work("request", 0.1)
    frames_off.frame(2.0)
    assert frames_off._canary is None and not frames_off._spikes and not frames_off._tasks and not frames_off._server
    print(f"  frame times: spikes classed ours / server / gil / game, gaps apart - \"{frame_summary[:90]}...\"")


def check_script() -> None:
    """The user script's lookup: autoexec.ps1 in the data folder (paths.DATA - sdk_mods/.helios_tracker/, whichever the
    install), its log beside it; the old place beside the .sdkmod: not looked at."""
    import tempfile  # noqa: PLC0415

    from helios_tracker import paths  # noqa: PLC0415
    from helios_tracker.script import find_script  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        script_data = Path(tmp) / "sdk_mods" / ".helios_tracker"
        script_data.mkdir(parents=True)
        (script_data.parent / "helios_tracker.autoexec.ps1").write_text("")  # (the old place)
        assert find_script(script_data) is None, "only the data folder's"
        (script_data / "autoexec.ps1").write_text("")
        assert find_script(script_data) == (script_data / "autoexec.ps1", script_data / "autoexec.log")
    assert find_script.__defaults__ == (paths.DATA,), "the data folder by default"
    # one data folder whichever the install: a folder install's too (not the package - the user: code only there)
    assert paths.SDKMOD is None and paths.DATA == paths.PACKAGE.parent / ".helios_tracker", paths.DATA
    print("  user script: autoexec.ps1 in the data folder (sdk_mods/.helios_tracker/, a folder install's too), its log beside it")


def check_travel() -> None:
    """travel.py: a map without a fast travel station -> the nearest maps with one (probe_level_exits_VOGChamber_P.txt's
    links, a few): the unlocked ones first, every one at the same count, a map with a station of its own left out; the
    Travel table rebuilt only when the unlocked stations change, named as the game names the maps."""
    from types import SimpleNamespace as ns  # noqa: PLC0415

    from helios_tracker import games as travel_games  # noqa: PLC0415
    from helios_tracker.travel import Travel, via_maps  # noqa: PLC0415

    travel_links = [("BanditSlaughter_P", "Fridge_P"), ("Fridge_P", "BanditSlaughter_P"), ("Fridge_P", "Frost_P"),
                    ("Frost_P", "Fridge_P"), ("Sanctuary_Hole_P", "Sanctuary_Hole_P"), ("caverns_p", "Sanctuary_Hole_P"),
                    ("Ice_P", "Sanctuary_Hole_P"), ("Sanctuary_P", "Ice_P"), ("Ice_P", "Sanctuary_P"),
                    ("VOGChamber_P", "VOGChamber_P"), ("Boss_Cliffs_P", "VOGChamber_P"), ("Sanctuary_P", "VOGChamber_P"),
                    ("Deep_P", "BanditSlaughter_P"), ("Lonely_P", "Lonely_P"), ("TundraTrain_P", "None")]
    travel_stations = [("TheFridge", "Fridge_P"), ("IceWest", "Frost_P"), ("Caverns", "caverns_p"), ("IceEast", "Ice_P"),
                       ("Sanctuary", "Sanctuary_P"), ("Cliffs_Boss", "Boss_Cliffs_P"), ("TundraTrain", "None")]
    all_unlocked = [n for n, _ in travel_stations]
    via_all = via_maps(travel_links, travel_stations, all_unlocked)
    assert via_all == {"banditslaughter_p": (["Fridge_P"], 1), "sanctuary_hole_p": (["Ice_P", "caverns_p"], 1),
                       "vogchamber_p": (["Boss_Cliffs_P", "Sanctuary_P"], 1)}, via_all  # (Deep_P: nothing leads in)
    # The Fridge not unlocked: the nearest unlocked one (Three Horns - Valley, two exits); nothing unlocked: any station
    via_locked = via_maps(travel_links, travel_stations, ["IceWest"])
    assert via_locked["banditslaughter_p"] == (["Frost_P"], 2) and via_locked["sanctuary_hole_p"] == (["Ice_P", "caverns_p"], 1), via_locked
    assert via_maps(travel_links, travel_stations, [])["banditslaughter_p"] == (["Fridge_P"], 1)

    real_game = travel_games.GAME
    travel_games.GAME = travel_games.make_profile("BL2")
    try:
        reads = []
        travel_games.GAME.world.travel_network = lambda: (reads.append(1), (travel_links, travel_stations))[1]
        unlocked_now = list(all_unlocked)
        travel_games.GAME.world.unlocked_stations = lambda pc_obj: unlocked_now
        titles = {"Fridge_P": "The Fridge", "Frost_P": "Three Horns - Valley", "Ice_P": "Three Horns - Divide",
                  "caverns_p": "Caustic Caverns", "Sanctuary_P": "Sanctuary"}  # (Boss_Cliffs_P: no name - left out)
        travel_table = Travel()
        assert travel_table.update(ns(), titles.get) is True and reads == [1], reads
        assert travel_table.via == {"banditslaughter_p": {"v": ["The Fridge"], "n": 1},
                                    "sanctuary_hole_p": {"v": ["Caustic Caverns", "Three Horns - Divide"], "n": 1},
                                    "vogchamber_p": {"v": ["Sanctuary"], "n": 1}}, travel_table.via
        assert travel_table.update(ns(), titles.get) is False and reads == [1]  # the same stations: nothing rebuilt
        unlocked_now.remove("TheFridge")
        assert travel_table.update(ns(), titles.get) is True and reads == [1], "the network read once"
        assert travel_table.via["banditslaughter_p"] == {"v": ["Three Horns - Valley"], "n": 2}, travel_table.via
        assert travel_table.update(None, titles.get) is False  # (no controller yet)
        travel_games.GAME = travel_games.make_profile("BL1")  # not probed: the feature left out, nothing read
        assert travel_games.TRAVELHINTS not in travel_games.GAME.features and Travel().update(ns(), titles.get) is False
    finally:
        travel_games.GAME = real_game
    print("  travel: a map without fast travel -> the nearest with it (unlocked first, ties kept), rebuilt on a new station")


def check_games_import() -> None:
    """The games package imports without the SDK (a child Python, no fakes - the files worker imports the mod's modules
    so, under another name): its profiles registered, none picked (pick(): the mod's boot), a profile's parts built."""
    import subprocess  # noqa: PLC0415

    child = (
        "import sys, types\n"
        "pkg = types.ModuleType('helios_work'); pkg.__path__ = [sys.argv[1]]; sys.modules['helios_work'] = pkg\n"
        "import helios_work.games as g\n"
        "p = g.make_profile('BL1')\n"
        "print(sorted(g._PROFILES), g.GAME, sorted(p.parts), 'unrealsdk' in sys.modules or 'mods_base' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", child, str(ROOT / "helios_tracker")], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ("['AoDK', 'BL1', 'BL1E', 'BL2', 'TPS'] None ['assets', 'damage', 'items', 'missions', 'objects', "
                                  "'pawns', 'shops', 'skills', 'ui', 'world'] False"), (out.stdout, out.stderr[-500:])
    print("  games: imported without the SDK (the files worker's way), the profiles registered, none picked before boot")


def check_parts_contract() -> None:
    """Every game's parts keep Borderlands 2's contract (profiles.md "The rules"): each a subclass of BL2's part, its
    public methods BL2's with the same parameters, none of its own (a method only one game has: called through the base
    type behind a test - the hole the features once were)."""
    import inspect  # noqa: PLC0415

    from helios_tracker import games as contract_games  # noqa: PLC0415

    base = contract_games.make_profile("BL2")
    checked = 0
    for game in sorted(contract_games._PROFILES):
        made = contract_games.make_profile(game)
        assert set(made.parts) == set(base.parts), (game, sorted(made.parts))
        for part_name, part in made.parts.items():
            ref, own = type(base.parts[part_name]), type(part)
            assert issubclass(own, ref), (game, part_name, own, ref)
            public = {a for a in dir(own) if not a.startswith("_") and callable(getattr(own, a)) and a != "level_changed"}
            ref_public = {a for a in dir(ref) if not a.startswith("_") and callable(getattr(ref, a)) and a != "level_changed"}
            assert public == ref_public, (game, part_name, "public methods only one game has", sorted(public ^ ref_public))
            for attr in public:
                want = list(inspect.signature(getattr(ref, attr)).parameters)
                got = list(inspect.signature(getattr(own, attr)).parameters)
                assert got == want, (game, f"{part_name}.{attr}", got, want)
                checked += 1
    print(f"  parts: every game's {checked} public methods BL2's, the same parameters")


def check_shared_names() -> None:
    """The rule (profiles.md "the main code doesn't know other ways exist"): the shared code - the mod's modules, the
    formats, the profiles' base, Borderlands 2's parts and files (every game's default) - never names a game with its
    own code (a folder of its own: Borderlands 1) nor imports from it; that game's way, and the why of it, live in its
    folder. games/__init__.py registers the games: the one place naming them. (A game sharing BL2's code - the
    Pre-Sequel, Dragon Keep - may be named in it as context.) Probe files (probe_bl1_*.txt) are evidence: not a mention."""
    import re  # noqa: PLC0415

    pkg = ROOT / "helios_tracker"
    shared = [*pkg.glob("*.py"), *(pkg / "formats").glob("*.py"), pkg / "games" / "base.py",
              *(pkg / "games" / "bl2").rglob("*.py")]
    mention = re.compile(r"\bbl1\b|borderlands 1\b|\bbl1(?:map|fonts|textures)\b|\bupk_bl1\b|games[./]bl1\b|\bfrom \.+bl1\b", re.I)
    hits = [f"{f.relative_to(ROOT)}:{n}: {line.strip()[:120]}" for f in shared
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if mention.search(line)]
    assert not hits, "the shared code names another game's way (its folder's business):\n" + "\n".join(hits)
    print(f"  shared code: {len(shared)} files name no game with its own code")


def check_sdkmod() -> None:
    """paths.py run from inside a .sdkmod (a zip, imported in a child Python): it finds the zip, reads the page's
    files out of it, and writes to sdk_mods/.helios_tracker/ - created, not a folder the loader would import; the debug
    measurements off (paths.DIAGNOSTICS), unless a `diagnostics` file there says "on"."""
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import zipfile  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        sdk_mods = Path(tmp) / "sdk_mods"
        sdk_mods.mkdir()
        sdkmod = sdk_mods / "helios_tracker.sdkmod"
        with zipfile.ZipFile(sdkmod, "w") as z:
            z.write(ROOT / "helios_tracker" / "paths.py", "helios_tracker/paths.py")
            z.writestr("helios_tracker/__init__.py", "")
            z.write(ROOT / "helios_tracker" / "web" / "index.html", "helios_tracker/web/index.html")
        child = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "from helios_tracker import paths\n"
            "print(paths.SDKMOD); print(paths.DATA); print(len(paths.read('web/index.html') or b''));"
            " print(paths.read('web/nothing.js')); print(paths.DIAGNOSTICS)\n"
        )
        out = subprocess.run([sys.executable, "-c", child, str(sdkmod)], capture_output=True, text=True, check=True)
        found, data, size, missing, diagnostics = out.stdout.split("\n")[:5]
        assert Path(found) == sdkmod, out.stdout
        assert Path(data) == sdk_mods / ".helios_tracker" and Path(data).is_dir(), data
        assert int(size) == len((ROOT / "helios_tracker" / "web" / "index.html").read_bytes()), size
        assert missing == "None", missing
        assert diagnostics == "False", "a .sdkmod: no debug measurements"
        (Path(data) / "diagnostics").write_text("on\n")  # (a player's, for a bug report)
        out = subprocess.run([sys.executable, "-c", child, str(sdkmod)], capture_output=True, text=True, check=True)
        assert out.stdout.split("\n")[4] == "True", "the diagnostics file turns them on"
    print("  .sdkmod: page files read out of the zip, logs / caches in sdk_mods/.helios_tracker/, no debug measurements"
          " (unless its diagnostics file says on)")


def check_updater() -> None:
    """updater.py against a local stand-in for GitHub's releases API (tools/fake_release.py's format): a newer release
    found, downloaded, verified and swapped in for the .sdkmod; an older one ignored; a release whose zip says another
    version refused (ours untouched); a folder install never replaced."""
    import json  # noqa: PLC0415
    import re  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import threading  # noqa: PLC0415
    import zipfile  # noqa: PLC0415
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: PLC0415

    import build_sdkmod  # noqa: PLC0415
    from helios_tracker import paths, updater  # noqa: PLC0415

    served: dict[str, bytes] = {}

    class ReleaseHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = served.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *a: object) -> None:
            pass

    release_server = ThreadingHTTPServer(("127.0.0.1", 0), ReleaseHandler)
    threading.Thread(target=release_server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{release_server.server_address[1]}"

    def publish(tag: str, zip_version: str) -> None:
        served["/latest"] = json.dumps({"tag_name": tag, "html_url": f"{base}/page", "assets": [
            {"name": "helios_tracker.sdkmod", "browser_download_url": f"{base}/dl/{tag}"}]}).encode()
        served[f"/dl/{tag}"] = build_sdkmod.build(Path(upd_tmp) / f"{tag}.sdkmod", zip_version, quiet=True).read_bytes()

    def installed_version() -> str:
        with zipfile.ZipFile(upd_sdkmod) as z:
            return re.search(r'version = "(.*)"', z.read("helios_tracker/pyproject.toml").decode())[1]

    saved = paths.SDKMOD, paths.DATA, updater.SOURCE_OVERRIDE, updater.current_version
    with tempfile.TemporaryDirectory() as upd_tmp:
        upd_sdk_mods = Path(upd_tmp) / "sdk_mods"
        upd_sdkmod = build_sdkmod.build(upd_sdk_mods / "helios_tracker.sdkmod", "0.1.0", quiet=True)
        paths.SDKMOD, paths.DATA = upd_sdkmod, upd_sdk_mods / ".helios_tracker"
        updater.SOURCE_OVERRIDE = paths.DATA / "update_source.txt"
        updater.current_version = lambda: (0, 1, 0)
        try:
            assert updater.source() == updater.RELEASES_API, "GitHub without the dev override"
            paths.DATA.mkdir(parents=True)
            updater.SOURCE_OVERRIDE.write_text(f"{base}/latest\n", encoding="utf-8")
            publish("v0.0.9", "0.0.9")
            assert updater.check() is None, "older: nothing to do"
            publish("v0.1.1", "0.1.2")  # its zip says another version: refused
            upd_bad = updater.check()
            assert upd_bad is not None and upd_bad.version == (0, 1, 1), upd_bad
            try:
                updater.install(upd_bad)
                raise AssertionError("a zip of another version installed")
            except ValueError:
                pass
            assert installed_version() == "0.1.0" and not list(paths.DATA.glob("*.download")), "ours untouched"
            publish("v0.2.0", "0.2.0")
            upd_new = updater.check()
            assert upd_new is not None and upd_new.tag == "v0.2.0" and upd_new.page == f"{base}/page", upd_new
            assert updater.install(upd_new) == upd_sdkmod and installed_version() == "0.2.0", "swapped in"
            assert not (paths.DATA / updater.STAGED).exists(), "the download moved in, not left behind"
            upd_running = updater.RUNNING
            updater.RUNNING, updater.current_version = (0, 1, 0), lambda: (0, 2, 0)
            assert updater.pending() == (0, 2, 0), "installed for the next start: a reload runs it"
            updater.RUNNING = (0, 2, 0)
            assert updater.pending() is None, "running it already"
            updater.RUNNING = upd_running
            paths.SDKMOD = None
            assert not updater.can_install(), "a folder install: never replaced"
        finally:
            paths.SDKMOD, paths.DATA, updater.SOURCE_OVERRIDE, updater.current_version = saved
            release_server.shutdown()
    assert updater.parse_version("v1.2.3") == (1, 2, 3) and updater.parse_version("1.2") is None
    import helios_tracker as upd_mod  # noqa: PLC0415 - imported from the repo: a folder install
    assert upd_mod.update_button.is_hidden and upd_mod.auto_update.is_hidden, "folder install: no update options"
    upd_mod._start_check(auto=False)
    assert not upd_mod._update_busy[0], "folder install: never checks"
    assert updater.current_version() is not None, "ours read from the package's pyproject"
    # Reload Now is pressed in the mod's options menu, still open after it: switched to the new mod's options
    # (willow2_mod_menu's provider stack, faked; else its buttons call into the old module - nothing happened)
    class MenuOption:
        def __init__(self, identifier: str, children: tuple = ()) -> None:
            self.identifier, self.children = identifier, children

    class MenuMod:
        def __init__(self) -> None:
            self.opts = (MenuOption("port"), MenuOption("Check for Updates"))
            self.group = MenuOption("Options", self.opts)

        def iter_display_options(self) -> object:
            yield MenuOption("Options", self.opts)

    menu_old, menu_new, menu_extra = MenuMod(), MenuMod(), MenuOption("Enabled")  # (Enabled: the menu's own, kept)
    menu_provider = types.SimpleNamespace(mod=menu_old, options=(menu_extra, menu_old.group),
                                          drawn_options=[menu_extra, menu_old.group, *menu_old.opts])
    menu_other = types.SimpleNamespace(mod=object(), options=(), drawn_options=[MenuOption("port")])
    menu_fake = types.ModuleType("willow2_mod_menu")
    menu_fake.options_menu = types.SimpleNamespace(data_provider_stack=[menu_other, menu_provider])
    sys.modules["willow2_mod_menu"] = menu_fake
    try:
        updater.follow_menu(menu_old, menu_new)
    finally:
        del sys.modules["willow2_mod_menu"]
    assert menu_provider.mod is menu_new and menu_provider.drawn_options[2:] == list(menu_new.opts), menu_provider
    assert menu_provider.drawn_options[0] is menu_extra and menu_provider.drawn_options[1] is not menu_old.group
    assert menu_provider.options[1].identifier == "Options" and menu_provider.options[1] is not menu_old.group
    assert menu_other.drawn_options[0] not in menu_new.opts, "another mod's menu: untouched"
    updater.follow_menu(menu_old, menu_new)  # (no willow2_mod_menu: nothing done, nothing raised)
    # The Port slider: applied on leaving the options, not per step, and in a thread (a restart on the game thread froze
    # it); Open Map in Browser with it not applied yet: restarted first, then the page; after a disable: nothing started
    port_calls: list[str] = []
    port_saved = upd_mod._start, getattr(upd_mod.os, "startfile", None)
    upd_mod._start = lambda **_kw: port_calls.append("start")
    upd_mod.os.startfile = lambda url: port_calls.append("open " + url)

    def port_wait() -> None:
        for port_thread in [t for t in threading.enumerate() if t.name == "helios_tracker restart"]:
            port_thread.join(5)

    try:
        upd_mod._serving[0] = True
        upd_mod._on_port(None, 9000.0)
        assert port_calls == [] and upd_mod._port_changed[0], ("a slider step: nothing restarted", port_calls)
        upd_mod._open_page(None)
        port_wait()
        assert port_calls == ["start", "open " + upd_mod._url()] and not upd_mod._port_changed[0], port_calls
        port_calls.clear()
        upd_mod._open_page(None)
        assert port_calls == ["open " + upd_mod._url()], ("applied: just opened", port_calls)
        port_calls.clear()
        upd_mod._serving[0] = False
        upd_mod._restart_soon()
        port_wait()
        assert port_calls == [], ("disabled meanwhile: no server started", port_calls)
    finally:
        upd_mod._start = port_saved[0]
        if port_saved[1] is None:
            del upd_mod.os.startfile
        else:
            upd_mod.os.startfile = port_saved[1]
        upd_mod._serving[0] = upd_mod._port_changed[0] = False
    print("  updater: a newer release downloaded, verified and swapped in; older / mismatched / folder install left alone; an open options menu follows a reload")


def check_ingame_text() -> None:
    """i18n.py, the in-game text (options, the updater's boxes): the page's nine languages, every key in each, the same
    {placeholders} as English; the game's language picks the catalog (unknown: English)."""
    import string  # noqa: PLC0415

    from helios_tracker import i18n  # noqa: PLC0415

    page_langs = sorted(f.stem for f in (ROOT / "helios_tracker" / "web" / "i18n").glob("*.js") if f.stem != "index")
    assert sorted(i18n.TEXT) == page_langs, ("the page's languages", sorted(i18n.TEXT), page_langs)
    assert sorted(i18n.GAME_LANGS.values()) == page_langs, "every language reachable from a game language"

    def holes(text: str) -> set[str]:
        return {name for _, name, _, _ in string.Formatter().parse(text) if name}

    english = i18n.TEXT["en"]
    for lang, catalog in i18n.TEXT.items():
        assert catalog.keys() == english.keys(), (lang, sorted(catalog.keys() ^ english.keys()))
        for key, text in catalog.items():
            assert text.strip(), (lang, key, "empty")
            assert holes(text) == holes(english[key]), (lang, key, holes(text), holes(english[key]))
    try:
        i18n.set_game_language("FRA")
        assert i18n.language() == "fr" and i18n.t("update.ok") == "OK"
        assert i18n.t("update.latest", ours="v1.2.3") == "Vous avez la dernière version (v1.2.3)."
        i18n.set_game_language("TWN")
        assert i18n.t("update.cancel") == "取消"
        i18n.set_game_language("XYZ")
        assert i18n.language() == "en", "unknown: English"
        i18n.set_game_language("")
        assert i18n.t("check.name") == "Check for Updates"
    finally:
        i18n.set_game_language("")
    print(f"  in-game text: {len(i18n.TEXT)} languages x {len(english)} keys, placeholders matching English")


def check_damage_log() -> None:
    """The damage log (damage.py, games/bl2/damage.py, the hub's event channel - design.md "Damage log"): a hit read in
    its frame, what ran inside it linked to it (an effect applied, the killing blow, a player downed, a second wind), a
    player's id kept across respawns, a flood summed, an object's hit and its destruction, the events outside a hit;
    the channel's batches and catch-up (the stream, GET /damage), its byte cap, the switch off (a new session)."""
    import http.client  # noqa: PLC0415
    import json  # noqa: PLC0415
    import types  # noqa: PLC0415

    import unrealsdk  # noqa: PLC0415 - (the fake)

    from helios_tracker import damage as dmg, games, server as dmg_server  # noqa: PLC0415
    from helios_tracker import collector as dmg_col  # noqa: PLC0415
    from helios_tracker.server import Hub, TrackerServer  # noqa: PLC0415

    dns = types.SimpleNamespace

    class DClass:  # a class: its own name and its superclasses' (find_class below gives names)
        def __init__(self, *names: str) -> None:
            self.names, self.Name = set(names), names[0]
            self._get_address = lambda: id(self)

        def _inherits(self, cls: str) -> bool:
            return cls in self.names

    def dobj(address: int, cls: DClass, **kw: object) -> types.SimpleNamespace:
        return dns(_get_address=lambda: address, Class=cls, Name=f"{cls.Name}_{address:x}", **kw)

    saved_find_class = getattr(unrealsdk, "find_class", None)
    unrealsdk.find_class = lambda name: name
    games.GAME.damage._classes.clear()
    try:
        ai = DClass("WillowAIPawn", "WillowPawn", "Pawn")
        enemy = dobj(0x100, ai)
        enemy_mind = dobj(0x101, DClass("WillowMind", "AIController", "Controller"), Pawn=enemy)
        enemy_b = dobj(0x110, ai)
        player_cls = DClass("WillowPlayerPawn", "WillowPawn", "Pawn")
        player = dobj(0x200, player_cls)
        pc = dobj(0x201, DClass("WillowPlayerController", "PlayerController", "Controller"), Pawn=player)
        player.Controller = pc
        gun = dobj(0x300, DClass("WillowWeapon", "Weapon", "Inventory"), GetShortHumanReadableName=lambda: "Unkempt Harold")
        fire = dobj(0x400, DClass("WillowDamageTypeDefinition"))
        burning = dobj(0x410, DClass("StatusEffectDefinition"))
        sources = {kind: dns(_get_address=lambda a=a: a, Name=n, Class=DClass("Class")) for kind, a, n in (
            ("pistol", 0x500, "WillowDmgSource_Pistol"), ("status", 0x501, "WillowDmgSource_StatusEffect"),
            ("crush", 0x502, "DmgType_Crushed"))}

        def hit(instigator: object, health: float, shield: float = 0.0, crit: bool = False, source: str = "pistol",
                causer: object = gun, element: object = fire, previous: float = 1e6,
                slag: float = 0.0) -> types.SimpleNamespace:
            summary = dns(FinalDamage=health, DamageDealtToShields=shield, bWasCrit=crit, PreviousHealth=previous,
                          InitialDamage=health / 2 if slag else health, ExtraDamageDealtDueToAmplify=slag)
            return dns(Pipeline=dns(DamageSummary=summary, DamageInstigator=instigator, DamageTypeDef=element,
                                    DamageSource=sources[source]), DamageCauser=causer)

        hub = Hub()
        log = dmg.DamageLog(hub)
        log.name_actor = lambda actor, identity: {"n": str(actor.Name) if actor is not None else "?",
                                                  "m": f"{actor._get_address():x}" if actor is not None else None}
        log.name_what = lambda obj: {"n": str(obj.Name)}
        log.name_element = lambda obj: {"d": str(obj.Name)}
        clock = [1000]
        log._ms = lambda: clock[0]
        roles = {role for _, _, role in games.GAME.damage.hooks()}
        assert all(hasattr(log, "_on_" + role) for role in roles), ("every role the profile hooks: handled", roles)
        on = {role: log._handler(role) for role in roles}

        def call(role: str, obj: object, args: object = None) -> None:
            on[role](obj, args if args is not None else dns(), None, None)

        def batches() -> list[dict]:
            return [json.loads(b) for _, _, b in hub._events["damage"].batches]

        # a crit that applies a burn and kills: one row, its flags; the effect linked to it (its index)
        call("open", enemy, hit(pc, 120.5, crit=True))
        call("read", enemy, hit(pc, 120.5, crit=True))
        call("effect_start", dobj(0x600, DClass("StatusEffectsComponent"), Outer=enemy),
             dns(InstigatedBy=pc, DamageCauser=gun, StatusEffectDefinition=burning))
        call("died", enemy, dns())
        call("close", enemy)
        log.tick(True)
        assert log.hooked, "a page open, the option on, a game with the log: hooked"
        first = batches()[0]
        assert first["q"] == 1 and len(first["h"]) == 1, first
        crit_row = first["h"][0]
        you, them = crit_row[1], crit_row[2]
        assert crit_row[0] == 1000 and crit_row[3:6] == [120.5, 0.0, dmg.CRIT | dmg.KILL | dmg.EFFECT], crit_row
        assert first["v"] == [[1000, "fx+", them, you, 0, crit_row[6], first["v"][0][6]]], first["v"]
        assert first["a"][str(you)] == {"n": "WillowPlayerPawn_200", "m": "200"}, ("a player: named from their pawn", first["a"])
        assert first["w"][str(crit_row[6])] == {"n": "WillowWeapon_300"} and first["e"][str(crit_row[7])] == {"d": "WillowDamageTypeDefinition_400"}

        # a burn's tick (an effect's damage), the effect's end; a death outside any hit
        clock[0] = 1300
        call("open", enemy_b, hit(pc, 7.0, source="status"))
        call("read", enemy_b, hit(pc, 7.0, source="status"))
        call("close", enemy_b)
        call("effect_end", dobj(0x601, DClass("StatusEffectsComponent"), Outer=enemy_b),
             dns(ASE=dns(EventInstigator=pc, DamageCauser=gun, StatusEffectDefinition=burning)))
        call("died", enemy, dns())
        log.tick(True)
        second = batches()[1]
        assert second["h"][0][5] == dmg.TICK and second["h"][0][1] == you, second
        assert [e[1] for e in second["v"]] == ["fx-", "died"] and second["v"][0][4] == -1, second["v"]

        # downed by an enemy (its controller: the enemy's id), a second wind from a kill (inside the enemy's hit), up:
        # nothing more; downed again, bled out, up: a respawn - a new pawn, the same player's id, its map id sent again
        clock[0] = 2000
        call("open", player, hit(enemy_mind, 40.0, shield=60.0))
        call("read", player, hit(enemy_mind, 40.0, shield=60.0))
        call("downed", player, dns(Killer=enemy_mind))
        call("close", player)
        call("open", enemy, hit(pc, 300.0))
        call("read", enemy, hit(pc, 300.0))
        call("second_wind", player)
        call("died", enemy, dns())
        call("close", enemy)
        call("healthy", player)
        log.tick(True)
        third = batches()[2]
        down_row, wind_row = third["h"]
        assert down_row[1] == them and down_row[2] == you and down_row[5] == dmg.DOWNED, ("an AI's controller: its pawn's id", down_row)
        assert wind_row[5] == dmg.KILL | dmg.SECOND_WIND, wind_row
        assert [e[1:5] for e in third["v"]] == [["down", you, them, 0], ["wind", you, 0, 1]], third["v"]
        call("open", player, hit(enemy_mind, 50.0))
        call("read", player, hit(enemy_mind, 50.0))
        call("downed", player, dns(Killer=enemy_mind))
        call("close", player)
        call("dead_state", player, dns(InjuredDeadStateVal=dns(name="INJUREDDEAD_None")))
        call("dead_state", player, dns(InjuredDeadStateVal=dns(name="INJUREDDEAD_Start")))
        respawned = dobj(0x210, player_cls, Controller=pc)
        pc.Pawn = respawned
        call("healthy", respawned)
        call("open", respawned, hit(enemy_mind, 5.0))
        call("read", respawned, hit(enemy_mind, 5.0))
        call("close", respawned)
        log.tick(True)
        fourth = batches()[3]
        assert [e[1] for e in fourth["v"]] == ["down", "dead", "up"] and fourth["v"][2][5:] == ["respawn"], fourth["v"]
        assert fourth["h"][1][2] == you and fourth["a"] == {str(you): {"n": "WillowPlayerPawn_210", "m": "210"}}, \
            ("a respawned player: the same id, their new pawn's map id", fourth.get("a"))

        # a flood (crushing): summed per span, its row once the span is over
        clock[0] = 3000
        for crushed_at in (3000, 3001, 3002):
            clock[0] = crushed_at
            call("open", player, hit(enemy_mind, 0.25, source="crush", causer=None, element=None))
            call("read", player, hit(enemy_mind, 0.25, source="crush", causer=None, element=None))
            call("close", player)
        log.tick(True)
        assert all("h" not in b for b in batches()[4:]), "a flood's span not over: no hit yet (its source's name: sent)"
        clock[0] = 3000 + dmg.FOLD_MS
        log.tick(True)
        flood_row = batches()[-1]["h"][0]
        assert flood_row[3] == 0.8 and flood_row[5] == dmg.FOLDED and flood_row[8] == 3 and flood_row[7] == 0, flood_row
        assert json.loads(hub._events["damage"].defs["w"][str(flood_row[6])]) == {"n": "DmgType_Crushed"}, "no causer: the source"

        # an object: its hit read in its TakeDamage's POST, destroyed by it - the killing blow; one hit for nothing: no row
        breakable = dns(bCanTakeDirectDamage=True, bCanTakeRadiusDamage=True)
        barrel = dobj(0x700, DClass("WillowInteractiveObject"), bHasBeenKilled=False, InteractiveObjectDefinition=breakable,
                      MaxHealth=50.0, Health=50.0)
        call("object_open", barrel, hit(pc, 97.0))
        barrel.bHasBeenKilled, barrel.Health = True, 0.0
        call("object_close", barrel, hit(pc, 97.0))
        crate = dobj(0x710, DClass("WillowInteractiveObject"), bHasBeenKilled=False, InteractiveObjectDefinition=breakable,
                     MaxHealth=20.0, Health=20.0)
        call("object_open", crate, hit(pc, 0.0))
        call("object_close", crate, hit(pc, 0.0))
        # an object without health (its definition takes no damage - the map's rule, collector._health): not logged at
        # all, whatever the hit says (the user)
        no_health = dobj(0x711, DClass("WillowInteractiveObject"), bHasBeenKilled=False, MaxHealth=0.0, Health=0.0,
                         InteractiveObjectDefinition=dns(bCanTakeDirectDamage=False, bCanTakeRadiusDamage=False))
        call("object_open", no_health, hit(pc, 12.0))
        call("object_close", no_health, hit(pc, 12.0))
        # a pawn hit for nothing: no row either
        call("open", enemy_b, hit(pc, 0.0))
        call("read", enemy_b, hit(pc, 0.0))
        call("close", enemy_b)
        # a POST without its PRE (the hooks added mid-call): nothing; a read that fails: logged, the stack still paired
        call("close", enemy)
        call("open", enemy, hit(pc, 1.0))
        call("read", enemy, dns())
        call("close", enemy)
        assert not log._frames, "the frames paired"
        log.level_changed("Southern Shelf")
        log.tick(True)
        fifth = batches()[-1]
        assert len(fifth["h"]) == 1 and fifth["h"][0][3] == 97.0 and fifth["h"][0][5] == dmg.KILL, ("the barrel only", fifth["h"])
        # an object broken without its killed flag (a skag pile - the user: its card stayed in Realtime): its health
        # down to 0, the killing blow all the same; hit again at 0, not a second one
        skag_pile = dobj(0x730, DClass("WillowInteractiveObject"), bHasBeenKilled=False, InteractiveObjectDefinition=breakable,
                         MaxHealth=30.0, Health=30.0)
        call("object_open", skag_pile, hit(pc, 40.0))
        skag_pile.Health = 0.0
        call("object_close", skag_pile, hit(pc, 40.0))
        call("object_open", skag_pile, hit(pc, 5.0))
        call("object_close", skag_pile, hit(pc, 5.0))
        log.tick(True)
        pile_kill, pile_again = batches()[-1]["h"]
        assert pile_kill[5] == dmg.KILL and pile_again[5] == 0, ("broken: health 0 - its kill, once", pile_kill, pile_again)
        assert fifth["v"] == [[3250, "level", 0, 0, -1, "Southern Shelf"]], fifth["v"]
        # a barrel's fire on the ground (a damage area, its Owner the barrel - probe_damage_causer.py) burning the player
        # who set it off: the barrel's hit, not the player's own (the user)
        barrel_fire = dobj(0x720, DClass("WillowDamageArea", "Actor"), Owner=barrel)
        call("open", respawned, hit(pc, 5.0, causer=barrel_fire))
        call("read", respawned, hit(pc, 5.0, causer=barrel_fire))
        call("close", respawned)
        log.tick(True)
        fire_row = batches()[-1]["h"][0]
        assert fire_row[1] == fifth["h"][0][2] and fire_row[2] == you, ("the barrel's fire: the barrel's", fire_row)

        # a hit's extras (notes.md "Slag"): slag's bonus - its share of the hit (bonus / base + bonus) and who slagged the
        # target (the slag effects running on it: another player's; a burn's instigator left out); a hit past the
        # health left - its overkill; a plain hit - none
        slag_friend = dobj(0x202, DClass("WillowPlayerController", "PlayerController", "Controller"), Pawn=None)
        slagged_enemy = dobj(0x120, ai, StatusEffectComp=dns(ActiveStatusEffects=[
            dns(StatusEffectDefinition=dns(StatusEffectType=dns(name="STATUS_EFFECT_Amp")), EventInstigator=slag_friend),
            dns(StatusEffectDefinition=dns(StatusEffectType=dns(name="STATUS_EFFECT_Ignite")), EventInstigator=pc)]))
        for slag_args in (hit(pc, 200.0, slag=100.0), hit(pc, 80.0, previous=30.0), hit(pc, 5.0)):
            call("open", slagged_enemy, slag_args)
            call("read", slagged_enemy, slag_args)
            call("close", slagged_enemy)
        log.tick(True)
        slag_row, overkill_row, plain_row = batches()[-1]["h"]
        assert slag_row[8] == 0 and slag_row[9]["g"] == 0.5 and len(slag_row[9]["by"]) == 1 and \
            slag_row[9]["by"][0] not in (you, 0), ("slag's share, the friend who slagged it", slag_row)
        assert overkill_row[8:] == [0, {"o": 50.0}] and len(plain_row) == 8, ("overkill; a plain hit: no extras",
                                                                              overkill_row, plain_row)
        # a heal (notes.md "Healing"): an ally's hit converted - HealDamage inside its TakeDamage, its amount the hit's
        # FinalDamage: the row marked a heal, no overkill (the health given back past the health before); one outside
        # any hit: its own row
        heal_args = hit(slag_friend, 588.1, previous=100.0)
        call("open", respawned, heal_args)
        call("read", respawned, heal_args)
        call("healed", respawned, dns(Healer=slag_friend, Amount=588.1, bIsShieldRestore=False))
        call("close", respawned)
        call("healed", respawned, dns(Healer=slag_friend, Amount=40.0, bIsShieldRestore=True))
        log.tick(True)
        heal_row, lone_heal_row = batches()[-1]["h"]
        assert heal_row[2] == you and heal_row[3] == 588.1 and heal_row[5] == dmg.HEAL and len(heal_row) == 8, heal_row
        assert lone_heal_row[2:6] == [you, 0.0, 40.0, dmg.HEAL], ("a shield restored outside a hit", lone_heal_row)
        # a hit converted to healing that runs no damage-taken skill events (no read - the user saw no heal at all):
        # HealDamage's amount its row, the hit's causer what dealt it
        unread_heal = hit(slag_friend, 900.0)
        call("open", respawned, unread_heal)
        call("healed", respawned, dns(Healer=slag_friend, Amount=750.5, bIsShieldRestore=False))
        call("close", respawned)
        log.tick(True)
        unread_row = batches()[-1]["h"][0]
        assert unread_row[1:6] == [heal_row[1], you, 750.5, 0.0, dmg.HEAL] and unread_row[6] == crit_row[6], (
            "a heal without a read: its own row", unread_row)
        # a projectile (a new object each shot - probe_projectile.py): its weapon's hit (its Owner, an Inventory); an
        # enemy's, no weapon: its Definition's - shared by every shot of its kind
        projectile_cls = DClass("WillowProjectile", "Projectile", "Actor")
        spore = dobj(0x810, DClass("ProjectileDefinition"))
        for proj_args in (hit(pc, 30.0, causer=dobj(0x800, projectile_cls, Owner=gun, Definition=spore)),
                          hit(enemy_mind, 9.0, causer=dobj(0x801, projectile_cls, Owner=None, Definition=spore)),
                          hit(enemy_mind, 9.0, causer=dobj(0x802, projectile_cls, Owner=None, Definition=spore))):
            call("open", slagged_enemy, proj_args)
            call("read", slagged_enemy, proj_args)
            call("close", slagged_enemy)
        log.tick(True)
        rocket_row, spore_row, spore_row_b = batches()[-1]["h"]
        assert rocket_row[6] == crit_row[6], ("a projectile's hit: its weapon's (the gun's id)", rocket_row, crit_row)
        assert spore_row[6] == spore_row_b[6] != crit_row[6], ("an enemy's projectiles: one id, their definition's", spore_row)

        # a co-op client (damage_client.py - notes.md "A co-op client"): none of the host's hooks run there - its own,
        # strict (the user): another's hit not logged (no "?" rows - the user); ours, its damage number's (split shield then health by
        # the shield the victim had); what the victims lost past our rows, the "unattributed" actor's - one row a
        # second; a death (TornOff) an event; an object without health not logged
        cl_roles = {role for _, _, role in games.GAME.damage.hooks(True)}
        assert cl_roles == {"client_hit", "client_object_hit", "client_number", "client_gone"}, cl_roles
        cl_hub = Hub()
        cl_log = dmg.DamageLog(cl_hub)
        cl_log.name_actor = lambda actor, identity: {"n": str(actor.Name) if actor is not None else "?"}
        cl_log.name_what = lambda obj: {"n": str(obj.Name)}
        cl_log.name_element = lambda obj: {"d": str(obj.Name)}
        cl_clock = [5000]
        cl_log._ms = lambda: cl_clock[0]
        cl_me = dobj(0x900, player_cls, Controller=None, HealthVar=500.0, ShieldVar=100.0)
        cl_host = dobj(0x901, player_cls, Controller=None, HealthVar=500.0, ShieldVar=0.0)
        cl_enemy = dobj(0x910, ai, HealthVar=1000.0, ShieldVar=50.0)
        cl_pile = dobj(0x920, DClass("WillowInteractiveObject"), Health=30.0, MaxHealth=30.0, InteractiveObjectDefinition=breakable)
        cl_rock = dobj(0x921, DClass("WillowInteractiveObject"), Health=0.0, MaxHealth=0.0,
                       InteractiveObjectDefinition=dns(bCanTakeDirectDamage=False, bCanTakeRadiusDamage=False))
        cl_real_local = games.GAME.pawns.local
        games.GAME.pawns.local = lambda cl_pc: cl_me
        try:
            cl_log.tick(True, True)
            assert cl_log.hooked and cl_log.client, "a client: its own hooks"
            cl_on = {role: cl_log._handler(role) for role in cl_roles}

            def cl_hit(victim: object, attacker: object, at: tuple = (0.0, 0.0, 0.0)) -> None:
                cl_on["client_object_hit" if victim.Class.Name == "WillowInteractiveObject" else "client_hit"](
                    victim, dns(SomePawn=attacker, Pipeline=dns(DamageTypeDef=fire), HitLocation=dns(X=at[0], Y=at[1], Z=at[2])),
                    None, None)

            def cl_number(amount: float, flags: int, at: tuple) -> None:
                cl_on["client_number"](None, dns(DamageEventData=dns(
                    TotalDamageForDamageType=amount, DamageEventFlags=flags, DamageTypeDefinition=fire,
                    DamageLocation=dns(X=at[0], Y=at[1], Z=at[2]))), None, None)

            cl_hit(cl_enemy, cl_host)  # the host's: no amount - no row (its damage: the unattributed loss)
            cl_hit(cl_enemy, cl_me, (10.0, 0.0, 0.0))  # ours: its number just after, at its place - a crit, 80
            cl_number(80.0, 1, (12.0, 0.0, 0.0))
            cl_hit(cl_rock, cl_me)  # (no health: nothing)
            cl_hit(cl_pile, cl_me, (500.0, 0.0, 0.0))  # ours, its number never comes: it did nothing - no row (the user
            # saw "?" on an enemy they can't damage)
            cl_enemy.HealthVar, cl_enemy.ShieldVar = 870.0, 0.0  # lost 50 shield + 130 health: ours 50 + 30, 100 unexplained
            cl_clock[0] = 5200
            cl_log.tick(True, True)
            cl_first = json.loads(cl_hub._events["damage"].batches[-1][2])  # (the first: our own definition, at the first tick)
            (cl_our_row,) = cl_first["h"]
            cl_enemy_id = cl_our_row[2]
            assert cl_our_row[2] == cl_enemy_id and cl_our_row[3:6] == [30.0, 50.0, dmg.CRIT], ("ours: its number, shield first", cl_our_row)
            # the unexplained loss: once its second is over, the "unattributed" actor's
            cl_clock[0] = 6300
            cl_log.tick(True, True)
            cl_unexplained = json.loads(cl_hub._events["damage"].batches[-1][2])
            cl_rest_row = cl_unexplained["h"][0]
            assert cl_rest_row[0] == 5200 and cl_rest_row[2] == cl_enemy_id and cl_rest_row[3:6] == [100.0, 0.0, 0], cl_rest_row
            assert cl_unexplained["a"][str(cl_rest_row[1])] == {"k": "unattributed"}, cl_unexplained["a"]
            # its death: an event; regen then a loss - only the loss
            cl_on["client_gone"](cl_enemy, dns(), None, None)
            cl_enemy.HealthVar = 900.0
            cl_log.tick(True, True)
            cl_enemy.HealthVar = 850.0
            cl_clock[0] = 7400
            cl_log.tick(True, True)
            cl_clock[0] = 8500
            cl_log.tick(True, True)
            cl_later = [json.loads(b) for _, _, b in cl_hub._events["damage"].batches][-2:]
            assert cl_later[0]["v"][0][1:3] == ["died", cl_enemy_id], cl_later[0]
            assert cl_later[1]["h"][0][3] == 50.0, ("a rise is no damage", cl_later[1])
            cl_log.tick(True, False)
            assert not cl_log.client, "a host again: the host's hooks"
        finally:
            games.GAME.pawns.local = cl_real_local

        # its cost measured (the user: check the impacts): reported in the mod's log every 30 s like frames.py's, debug
        # only - per hook role, the tick's draining, the busiest second -, then from zero; off: nothing
        assert log.stats["roles"]["open"][0] > 0 and log.stats["drains"] > 0, log.stats
        dmg_report_lines: list[str] = []
        dmg_real_log, dmg.log = dmg.log, dmg_report_lines.append
        try:
            dmg_was_diag, dmg_was_next = log.diagnostics, log._next_report
            log.diagnostics, log._next_report = False, 1.0
            log._report(1e9)
            assert not dmg_report_lines and log.stats["hook_calls"], "diagnostics off: no report, nothing reset"
            log.diagnostics = True
            log._report(1e9)
            assert len(dmg_report_lines) == 1 and "busiest second" in dmg_report_lines[0] and "read " in \
                dmg_report_lines[0] and "tick " in dmg_report_lines[0], dmg_report_lines
            assert log.stats["hook_calls"] == 0 and not log.stats["roles"], "reported: from zero"
            log._report(1e9 + 60)
            assert len(dmg_report_lines) == 1, "no hits since: no report"
            log.diagnostics, log._next_report = dmg_was_diag, dmg_was_next
        finally:
            dmg.log = dmg_real_log
        # the stream: a new page told to catch up; one a batch behind gets it; the catch-up: every definition, the batches
        events = hub._events["damage"]
        last_seq = events.seq
        head = json.loads(events.since(None))
        assert head["catchup"] == 1 and head["seq"] == last_seq and head["sid"] == events.sid and head["t0"] == log.t0_epoch, head
        behind = json.loads(events.since(last_seq - 1))
        assert behind["sid"] == events.sid and [b["q"] for b in behind["b"]] == [last_seq], behind
        assert json.loads(events.since(last_seq - dmg_server.EVENTS_STREAM - 1)).get("catchup") == 1, "too far behind: a catch-up"
        catch_head, catch_batches, catch_tail = hub.event_history("damage", 2)
        caught = json.loads(catch_head + ",".join(catch_batches) + catch_tail)
        assert [b["q"] for b in caught["b"]] == list(range(3, last_seq + 1)), [b["q"] for b in caught["b"]]
        assert caught["defs"]["a"][str(you)]["m"] == "210", ("the definitions: the latest", caught["defs"])

        # over HTTP: the catch-up as one JSON (written in pieces), any CORS like the rest
        dmg_http = TrackerServer("127.0.0.1", 0, hub)
        try:
            dmg_conn = http.client.HTTPConnection("127.0.0.1", dmg_http.port, timeout=5)
            dmg_conn.request("GET", "/damage?since=0", headers={"Origin": "http://localhost"})
            dmg_res = dmg_conn.getresponse()
            over_http = json.loads(dmg_res.read())
            assert dmg_res.status == 200 and dmg_res.headers["Access-Control-Allow-Origin"] == "http://localhost"
            assert [b["q"] for b in over_http["b"]] == list(range(1, last_seq + 1)) and over_http["seq"] == last_seq, over_http["seq"]
            dmg_conn.close()
        finally:
            dmg_http.stop()

        # the byte cap: the oldest batches dropped, the definitions kept
        saved_cap = dmg_server.EVENTS_KEEP_BYTES
        dmg_server.EVENTS_KEEP_BYTES = sum(len(b) for _, _, b in events.batches) - 1
        try:
            hub.publish_events("damage", '{"h":[]}', {}, log.t0_epoch)
        finally:
            dmg_server.EVENTS_KEEP_BYTES = saved_cap
        assert events.batches[0][0] > 1 and events.defs["a"], "the oldest dropped, the definitions kept"

        # switched off: the hooks out, its history dropped - a new session (the pages told to catch up); no work after
        old_sid = events.sid
        log.set_enabled(False)
        assert not log.hooked and not events.batches and events.sid != old_sid
        assert json.loads(events.since(events.seq - 1)).get("catchup") == 1, "a page up to date: told the session changed"
        call("open", enemy, hit(pc, 1.0))  # (a hook's call can't come once removed - a direct call: still nothing kept)
        log.tick(True)
        assert not log.hooked and not events.batches, "off: never hooked again by the tick"
        log.set_enabled(True)
        log.tick(False)
        assert not log.hooked, "no page: no hooks"

        # the collector's namers: a weapon by its game name, an element as an item's (inspector.element_of)
        namer = dmg_col.Collector(Hub())
        assert namer._damage_what(gun) == {"n": "Unkempt Harold"}, namer._damage_what(gun)
        assert namer._damage_what(sources["crush"]) == {"n": "DmgType_Crushed", "raw": 1}
        assert namer._damage_element(fire)["d"] == "WillowDamageTypeDefinition_400"
        print(f"  damage log: {len(roles)} hook roles; a crit / burn / kill / downed / second wind / respawn / flood / barrel"
              f" linked as the game calls them; the stream, the catch-up over HTTP, the byte cap, the switch off")
    finally:
        games.GAME.damage._classes.clear()
        if saved_find_class is None:
            del unrealsdk.find_class
        else:
            unrealsdk.find_class = saved_find_class


def main() -> None:
    _install_fakes()
    check_helios_tracker()
    check_frames()
    check_script()
    check_travel()
    check_games_import()
    check_shared_names()
    check_parts_contract()
    check_sdkmod()
    check_updater()
    check_ingame_text()
    check_damage_log()
    print("OK")


if __name__ == "__main__":
    main()
