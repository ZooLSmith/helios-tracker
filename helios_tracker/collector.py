"""
Game side: reads the current level and what's in it, and publishes plain JSON to the Hub.

Runs on the game thread only (from the PostRender hook). Nothing here is kept across frames except
WeakPointers; the map image extraction goes to a background thread, which only reads files.

World -> map (verified in game on Sanctuary and Southern Shelf, fits within 0.07 movie px):
    c = volume.BrushComponent.Bounds.Origin, upp = volume.UnrealUnitsPerPixel * 4
    movie x = (Y - c.Y) / upp, movie y = -(X - c.X) / upp      (world +X = map up, +Y = right)
The page does the conversion; the level payload carries c, upp and the volume's north offset.
"""

import json
import math
import struct
import threading
import time
from typing import Any

import unrealsdk
from mods_base import ENGINE, get_pc
from unrealsdk.unreal import WeakPointer

from .amounts import pickup_amount
from .damage import DamageLog
from .inspector import (buff_info, card_keys, discoverable, element_frame, element_of, explosion_info, ground_item, is_gear,
                        plant_info, players_complete, players_parts, read_players)
from . import games, levelmap, lootodds, updater
from .gamedir import game_dir
from .missions import MissionLog, mission_id
from .missions import objective_index as _mission_index
from .shops import ShopReader
from .travel import Travel
from .skills import SkillReader
from .frames import FRAMES
from .paths import DIAGNOSTICS
from .server import Hub
from .util import (addr, call_str, def_name, exp_level, field, item_name, level_changed, log, log_error, named,
                   on_level_change, player_info, rarity_table, reader, try_)

LEVEL_CHECK_EVERY = 1.0  # s
SCAN_EVERY = 120.0  # s between full pickup scans: a safety net, new ones come from the spawn hook
                    # (each find_all walks every object in the game: ~10 ms, a hitch - measured)
ITEMS_PER_UPDATE = 1  # gear pickups' item records built per state update (function calls, parts: a few ms each)
HEALTH_EVERY = 4  # updates between health reads of a pawn (function calls: the costly part of an update)
OBJECTS_EVERY = 120.0  # s between full interactive object scans: a safety net (~11 ms); objects that
                       # spawn / get their balance / are destroyed later come from hooks
PLAYERS_EVERY = 2.0  # s between player inspections (gear, backpack, skills)
MISSIONS_EVERY = 1.0  # s between quest marker reads (owners can move: escorts, NPCs); also the
                      # mission log's fast pass (the tracked / active missions only)
PLACED_UU = 50.0  # how far a co-op client's level challenge object may be from the map package's one it is (_placed_at)
MISSION_LOG_EVERY = 5.0  # s between full mission log passes (every mission's status: ~290 entries)
MAX_PAWNS = 1000  # PawnList walk guard
VIDEO_GAP = 2.0  # s without a tick: the frames stopped - a video played (ticks: at least 1 per s otherwise)
VIDEO_SPARE = 5.0  # s past a video's length: over even if the frames never stopped
SCENE_RECHECK = 1.0  # s: an in-engine cutscene's Matinees - how long they still play - read this often
SCENE_DRIFT = 0.5  # s: the page's count this far from the scene's real position - sent again
AREAS_EVERY = 1.0  # s between reads of the discovered areas (pc.DiscoveredWorldAreas: ~50 structs)
LOOTED_EVERY = 1.0  # s between checks of unlooted containers (two property reads each, round robin)
LOOTED_PER_PASS = 15  # containers checked per pass, round robin (the host: the usability hook says it at once - this
                     # is the safety net; ~0.1 ms each)
LOOTED_PER_PASS_CLIENT = 60  # (a co-op client: no hook - the check is how it learns: all of them, each pass)
SHOPS_EVERY = 2.0  # s between vending machine reads (their stock: new items only after a sale / restock)
SHOPS_RETRY = 0.1  # s: item records left to build (a few ms per pass) - the next pass this soon
PLAYERS_RETRY = 0.1  # s: gear cards left to build (inspector.ITEMS_SECONDS per pass) - the next pass this soon
SLOW_MS = 4.0  # a task taking longer than this on the game thread is reported (it can cause a hitch)
RECORDS_SECONDS = 0.002  # per tick, building the records of newly found interactive objects (a scan's backlog)
INCOMPLETE_EVERY = 1.0  # s between retries of object records built before their definition arrived
PICKUP_RETRY_EVERY = 1.0  # s between retries of a pickup's description built before its item arrived (_pickup_info)
SLOW_REPORT_EVERY = 30.0  # s between console reports of slow tasks
# A tick's periodic tasks (missions, areas, shops, looted...) start only while the tick (state included) is under
# this: the others wait for the next tick - their 1 s timers used to fire in the same tick, ~15 ms every second
# (frames.py's report). One a whole period late runs anyway (never starved at a low refresh rate).
TICK_BUDGET = 0.005  # s
INFO_REFRESH_PER_TICK = 2  # descriptions (names, allegiances) dropped per tick after a scan, rebuilt as read
ODDS_SECONDS = 0.003  # s per tick working out containers' loot odds (lootodds.odds_job: a tree in steps)
NEW_PAWN_INFOS_PER_TICK = 4  # new pawns described per tick (the others, the next ticks: a level's first tick had them
                             # all - 14 ms); ours always
PICKUP_RESTING_EVERY = 1.0  # s between full reads of a pickup at rest (its flag: games.GAME.objects.pickup_at_rest) - each tick
                            # meanwhile: only whether it's gone (picked up); a knocked one: back to every tick then
RECORD_SLOW_MS = 5.0  # an object record taking this long: its parts reported (the slow-task report)
RECORD_NAMED_MS = 20.0  # ...and this long: its definition named too
# the last object record's parts (s): names, exit, kind (plant / explosion), buff, loot (its pools), odds
_record_parts: dict[str, float] = {}
# An object definition's GetTargetName (a function call - up to 27 ms seen): once per definition and level (its
# objects get the same text from the game); cleared with the level (_clear_contents)
_target_names: dict[int, str] = {}
on_level_change(_target_names.clear)  # (by definition address: a level's)


class _Timings:
    """Measures the collector's tasks; reports the slow ones to the console now and then."""

    def __init__(self) -> None:
        self._slow: dict[str, list[float]] = {}
        self._sizes: dict[str, int] = {}  # context for the report (largest seen): pawns, pickups...
        self._next_report = 0.0

    def add(self, name: str, ms: float) -> None:
        """A part of a slow task (e.g. "state.pawns"): reported with the tasks."""
        self._slow.setdefault(name, []).append(ms)

    def size(self, name: str, n: int) -> None:
        self._sizes[name] = max(n, self._sizes.get(name, 0))

    def run(self, name: str, fn, *args: Any) -> None:  # noqa: ANN001
        start = time.perf_counter()
        try:
            fn(*args)
        except Exception as ex:  # noqa: BLE001
            log_error(name, ex)
        ms = (time.perf_counter() - start) * 1000
        FRAMES.task(name, ms)  # (the frame's breakdown: frames.py)
        if ms > SLOW_MS:
            self._slow.setdefault(name, []).append(ms)
        now = time.monotonic()
        if self._slow and now >= self._next_report:
            self._next_report = now + SLOW_REPORT_EVERY
            parts = [f"{n} max {max(v):.1f} ms ({len(v)}x)" for n, v in sorted(self._slow.items())]
            sizes = f" [up to {', '.join(f'{v} {k}' for k, v in sorted(self._sizes.items()))}]" if self._sizes else ""
            log(f"slow game-thread tasks (> {SLOW_MS:.0f} ms) in the last {SLOW_REPORT_EVERY:.0f} s: {', '.join(parts)}{sizes}")
            self._slow.clear()
            self._sizes.clear()


_language: list[str] = []


def game_language() -> str:
    """The game's language (Core.Object's static GetLanguage: "INT", "FRA", "RUS"... - the game thread only: read
    the first time), "" unknown: the page's language by default, its fonts' library (gamefonts.font_library)."""
    if not _language or not _language[0]:  # (an empty read - the mod loading early - tried again next time)
        _language[:] = [try_(lambda: str(unrealsdk.find_class("Object").ClassDefaultObject.GetLanguage()), "") or ""]
    return _language[0]


def _vital(value: float) -> float:
    """A current health / shield value for the page: truncated to a tenth (enough for the bars; the page rounds it as
    the game does - down for health, and a truncated tenth rounds down / to the nearest like the exact value: 57.96
    rounded to 58.0 first showed 58 where the game shows 57), 100 not "100.0"."""
    value = math.floor(float(value or 0) * 10) / 10
    return int(value) if value.is_integer() else value


def _vital_max(value: float) -> float:
    """A max health / shield for the page (sent on change, so precise costs nothing): the page rounds it as the current
    value - a tenth rounded first could push it past the next whole number."""
    value = round(float(value or 0), 4)
    return int(value) if value.is_integer() else value


def _player_number(pri: Any) -> dict[str, int]:
    """A player's number in the game for the damage log ({"o": PRI.PlayerID}, {} without a PRI): the server gives it,
    every client reads the same one - the page's own player first gave each player their own page's first colour."""
    number = try_(lambda: int(pri.PlayerID))
    return {"o": number} if number is not None else {}


def movie_length(name: str) -> float | None:
    """A cutscene video's length (s), from its Bink file's header (frames, then the frame rate as
    numerator / denominator at 28 / 32): <game>/WillowGame/Movies/<name>.bik, else a DLC's
    (DLC/<code name>/<Lic...>/Movies: Orchid_Intro.bik, 1948 frames at 29.97 = 65.0 s - the 65 s the game
    rendered nothing, probe_cutscene_watch.txt). None if not found / not a Bink file. The game names some with
    their extension ('TC_Marcus.bik', 'MegaIntro' without): dropped first (it looked for 'TC_Marcus.bik.bik')."""
    game = game_dir()
    if name and name.lower().endswith(".bik"):
        name = name[:-4]
    if game is None or not name:
        return None
    for folder in [game / "WillowGame" / "Movies", *sorted((game / "DLC").glob("*/*/Movies"))]:
        path = folder / f"{name}.bik"
        if path.is_file():
            with path.open("rb") as fh:
                head = fh.read(36)
            if len(head) < 36 or head[:3] not in (b"BIK", b"KB2"):
                return None
            frames = struct.unpack_from("<I", head, 8)[0]
            num, den = struct.unpack_from("<II", head, 28)
            return round(frames * den / num, 1) if num and den and frames else None
    return None


# map name -> the level's name as the game shows it ("" if no list knows it)
_level_names: dict[str, str] = {}


def level_name(map_name: str) -> str:
    """The level's name as the game shows it (the map screen's): its LevelDependencyLists, each read the game's
    way (games.GAME.world.level_name_in - BL2: GetFriendlyLevelNameFromMapName) - one list for the base game
    (GD_Globals.General.LevelList) and one per DLC, each knowing only its own maps (probe_area.txt:
    "Ice_P" -> "Three Horns - Divide"). Cached per map; "" if none knows it."""
    if (cached := _level_names.get(map_name)) is None:
        cached = ""
        for lst in try_(lambda: list(unrealsdk.find_all("LevelDependencyList", exact=False)), []) or []:
            if str(lst.Name).startswith("Default__"):
                continue
            if cached := try_(lambda lst=lst: games.GAME.world.level_name_in(lst, map_name), "") or "":
                break
        _level_names[map_name] = cached
    return cached


def current_playthrough() -> int:
    """The playthrough, 0-based (Normal 0, True Vault Hunter 1...), -1 if unknown: the game replication info's
    CurrentPlaythrough (probe_loot_odds2.txt - a property there; the controller only has a GetCurrentPlaythrough
    function: reading pc.CurrentPlaythrough failed silently, ammo amounts and the enemies' playthrough names with it)."""
    return try_(lambda: int(ENGINE.GetCurrentWorldInfo().GRI.CurrentPlaythrough), -1)


def pawn_display_name(pawn: Any) -> str:
    """An AI pawn's name as the game shows it, from properties only (no function call: the name
    functions crashed the game): its AIPawnBalanceDefinition's PlayThroughs[].DisplayName - the entry
    of the current playthrough (current_playthrough, 0-based; the entries' PlayThrough is 1-based) if it
    has a name, else the first one that has. "" if none."""
    balance = try_(lambda: pawn.BalanceDefinitionState.BalanceDefinition)
    entries = try_(lambda: list(balance.PlayThroughs), []) or [] if balance is not None else []
    names = [(try_(lambda e=e: int(e.PlayThrough), 0), try_(lambda e=e: str(e.DisplayName), "") or "") for e in entries]
    current = current_playthrough()
    return next((n for pt, n in names if n and pt == current + 1), "") or next((n for _, n in names if n), "")


def pickup_mission(inv: Any) -> dict[str, str] | None:
    """The mission a mission item is tied to (probe_pickups.txt): the one it gives (its
    MissionItemDefinition.MissionDirective - an ECHO log that starts "No Hard Feelings"; "k": "gives"),
    else the one whose objective it's for (AssociatedMissionObjective, its mission = the objective's
    Outer; "k": "for", "o": the objective). {"i": mission id, "n": its name (the game's), "k", "o"?}."""
    item_def = try_(lambda: inv.DefinitionData.ItemDefinition)
    if item_def is None:
        return None
    if (mission := try_(lambda: item_def.MissionDirective)) is not None:
        return {"i": mission_id(mission), "n": try_(lambda: str(mission.MissionName), "") or def_name(mission), "k": "gives"}
    objective = try_(lambda: item_def.AssociatedMissionObjective)
    mission = try_(lambda: objective.Outer) if objective is not None else None
    if mission is None or not hasattr(mission, "MissionName"):
        return None
    out = {"i": mission_id(mission), "n": try_(lambda: str(mission.MissionName), "") or def_name(mission), "k": "for",
           "o": try_(lambda: str(objective.ProgressMessage), "") or ""}
    # its objective's index in the mission (the page shows the item only while that objective is to do)
    if (index := try_(lambda: _mission_index(mission).get(objective._get_address()))) is not None:
        out["oi"] = index
    return out


def pretty_map_name(name: str) -> str:
    """ "SouthernShelf_P" -> "Southern Shelf": when the game has no name for the level (made up: marked raw)."""
    base = name.removesuffix("_P").removesuffix("_p").replace("_", " ")
    out = []
    for i, ch in enumerate(base):
        if i and ch.isupper() and base[i - 1].islower():
            out.append(" ")
        out.append(ch)
    return "".join(out)


# balance definition address -> (item pool names, most items one opening spawns, loot list names)
# - static per type
_loot_info: dict[int, tuple[list[str], int, list[str]]] = {}


def _configs_info(configs: Any) -> tuple[list[str], int]:
    """Loot configurations [{ConfigurationName, Weight, ItemAttachments[{ItemPool}]}] -> their pool
    names, and the most item slots (attachments: one item each) any single configuration has."""
    pools, slots = [], 0
    for cfg in try_(lambda: list(configs), []) or []:
        attachments = try_(lambda c=cfg: list(c.ItemAttachments), []) or []
        slots = max(slots, len(attachments))
        for att in attachments:
            if (pool := try_(lambda a=att: a.ItemPool)) is not None:
                pools.append(str(pool.Name))
    return pools, slots


def loot_info(io: Any, balance: Any) -> tuple[list[str], int, list[str]]:
    """What a container can hold, as (item pools, most items per opening, loot list names): its
    loot is rolled from those pools when it's opened (the items themselves only exist then). From
    its balance (per type, cached) - default loot + the loot lists it includes (named by the game's
    tier: EpicChestRedLoot, WeaponChestWhiteLoot...) - else the object's own Loot."""
    key = try_(lambda: balance._get_address()) if balance is not None else None
    if key is not None and key not in _loot_info:
        pools, slots = _configs_info(try_(lambda: balance.DefaultLoot))
        lists = []
        for lst in try_(lambda: list(balance.DefaultIncludedLootLists), []) or []:
            lists.append(str(lst.Name))
            more, more_slots = _configs_info(try_(lambda l=lst: l.LootData))
            pools += more
            slots = max(slots, more_slots)
        _loot_info[key] = (list(dict.fromkeys(pools)), slots, lists)  # pools unique, in order
    if key is not None and (_loot_info[key][0] or _loot_info[key][2]):
        return _loot_info[key]
    pools, slots = _configs_info(try_(lambda: io.Loot))
    return list(dict.fromkeys(pools)), slots, []


class Collector:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        # Unique across mod reloads (not 0, 1, 2...): an open page must see a reloaded mod's first
        # level as a new one, or it keeps its old pawns
        self.level_id = int(time.time() * 1000) % 1_000_000_000
        self._lock = threading.Lock()  # guards level_id / _level against the extraction thread
        self._level: dict[str, Any] | None = None
        self._level_key: tuple | None = None
        self.on_page: Any = None  # called when a page connects (the mod sets it: the game files' scan)
        self._video_at = 0.0  # a cutscene video started (monotonic time): cleared once the frames come back
        self._video_len: float | None = None
        self._video_gap = False  # the frames stopped since it started (the video playing)
        self._last_tick = 0.0
        # an in-engine cutscene (the script's cinematic mode): {"seq": its Matinee (WeakPointer) or None, "next"}
        self._scene: dict[str, Any] | None = None
        self._interps: tuple[int, list[Any]] | None = None  # (level id, the level's Matinees: WeakPointers)
        self._classes: dict[str, Any] = {}
        self._timings = _Timings()
        # features the player switched off (the mod's options: the Damage Log) - the level message's are the session's
        self.off_features: set[str] = set()
        self.damage = DamageLog(hub)  # (lives across resets: its history is the session's)
        self.damage.name_actor = self._damage_actor
        self.damage.name_what = self._damage_what
        self.damage.name_element = self._damage_element
        self.rate = 10.0  # updates per second (the mod's option; sent so the page can align on it)
        self._hook_seen = False
        self._usability_hook_seen = False
        self._vars_logged: set[str] = set()  # pawn kinds whose health / shield "Var" properties were compared
        self._drive_logged = False  # a driving player's health properties vs functions: logged once
        self.reset()

    def reset(self) -> None:
        """Forget the level (re-detected, and re-published, on the next tick)."""
        self._level_key = None
        self._next_level_check = 0.0
        self._clear_contents()

    def _clear_contents(self) -> None:
        level_changed()  # (every cache kept per level: the properties looked up, the target names, the profile's...)
        self._seats: dict[int, bool] = {}  # class address -> a vehicle seat's (_is_seat; addresses: per level, as above)
        self._areas = []
        # a co-op client's level challenge objects as the map's packages place them: [[x, y, z, number, challenge path]]
        # (games.GAME.objects.placed_challenges - loaded on a thread at the level change: _load_placed)
        self._placed: list[list[Any]] = []
        self._placed_loading = False  # (being loaded: a client's level challenge objects not known yet - _check_discovered)
        self._areas_found = False  # (the discovery areas: found once a level - _scan_objects)
        self._lookups: list[str] = []  # the level's actors to look up after an objects scan, one per tick (_lookup)
        # containers whose loot odds are to be worked out (their records: sent at once, the odds when done) - and the
        # job under way: (its object's key, its pointer, lootodds.odds_job)
        self._odds_queue: dict[tuple[int, str], WeakPointer] = {}
        self._odds_job: tuple[tuple[int, str], WeakPointer, Any] | None = None
        # pickups at rest (games.GAME.objects.pickup_at_rest): address -> (their last record, its item, the next full read)
        self._resting: dict[int, tuple[dict[str, Any], dict[str, Any] | None, float]] = {}
        # pickups described before their item arrived (a co-op client: the pickup replicated first) -> when to describe
        # them again (_pickup_info)
        self._pickup_retry: dict[int, float] = {}
        self._areas_json = ""
        self._next_scan = 0.0
        self._next_objects = 0.0
        self._next_players = 0.0
        # a players pass left gear cards to build (inspector's budget): the next one at PLAYERS_RETRY, outside the
        # tick's budget (its own bounds it - behind the tick budget a 40-item backpack took a minute, the pane
        # empty meanwhile, 2026-10-04); and whether this level / page got its first pass, built or not (the pane at once)
        self._players_pending = False
        self._players_shown = False
        self._next_missions = 0.0
        self._missions_json = ""
        self._tracker: WeakPointer | None = None  # the MissionTracker, found at each scan
        # The level's actors the game's mission markers read (games.GAME.missions.level_lookups: name -> class), found
        # at each objects scan, by name: "waypoints" (WillowWaypoint - a co-op client has no waypoint components, its
        # markers are worked out from them: _client_markers)...
        self._actors: dict[str, list[WeakPointer]] = {}
        self._actor_classes: dict[str, str] = {}  # (the lookups' classes, by name: the last scan's)
        self._world_levels: set[int] | None = None  # (_levels: this tick's, None until read)
        self._levels_reread = False  # (_world_level: read again this tick after a miss)
        self._client = False  # a co-op client (set at each objects scan): containers opened by their state alone
        # NPCs giving / taking back missions (their MissionDirectives: probe_directors.txt), by
        # pawn address -> (the pawn, [(mission, begins, ends)]): a co-op client's quest-giver markers
        self._givers: dict[int, tuple[WeakPointer, list[tuple[Any, bool, bool]]]] = {}
        self._next_log = 0.0
        self._log = MissionLog()
        self._travel = Travel()  # how to get to a map fast travel doesn't reach: "via" (the log's payload)
        self._active = False  # a page was connected last tick
        self._pickups: dict[int, WeakPointer] = {}  # by address: from scans and the spawn hook
        self._gear_classes: dict[int, bool] = {}  # item class address -> gear (cards on the map; per level: addresses)
        # pawn address -> (health, max, shield, shield max), read every HEALTH_EVERY updates
        self._health: dict[int, tuple[float, float, float, float]] = {}
        self._skills = SkillReader()  # every player's action skill, timed effects, melee cooldown
        self._state_n = 0
        self._info: dict[int, dict[str, Any]] = {}  # per-actor cached name/kind, by address
        self._stale_info: list[int] = []  # their addresses to refresh, a few per tick (after a scan: _scan)
        # pawns the game has had as its boss (GRI.BossPawn, the boss bar's) this level: (level id, address)
        self._boss_pawns: set[tuple[Any, int]] = set()
        self._pools_sent: tuple[int, int] | None = None  # (lootodds.version, POOLS' size) when last sent (None: send it)
        # Interactive objects don't move or get renamed: each record is built once per level
        self._object_records: dict[tuple[int, str], dict[str, Any] | None] = {}
        self._objects: dict[tuple[int, str], dict[str, Any]] = {}  # what the objects payload shows
        self._objects_dirty = False  # hooks changed it: publish on the next tick (batched)
        # objects a scan found, their record not built yet: built a few per tick (a level's first scan
        # has hundreds: one long hitch otherwise)
        self._pending_records: dict[tuple[int, str], WeakPointer] = {}
        self._incomplete: dict[tuple[int, str], WeakPointer] = {}  # records built before their definition: built again
        self._next_incomplete = 0.0
        self._unlooted: dict[tuple[int, str], WeakPointer] = {}  # lootable containers not opened yet
        self._domes: dict[tuple[int, str], WeakPointer] = {}  # air dome bubbles (a record's "dome"): their on / off re-read
        self._damageable: dict[tuple[int, str], WeakPointer] = {}  # objects with health (barrels...): re-read
        self._undiscovered: dict[tuple[int, str], WeakPointer] = {}  # level challenge objects ("lc") not found yet: re-read
        self._next_looted = 0.0
        self._next_domes = 0.0
        self._next_health = 0.0
        self._next_discovered = 0.0
        # The level's discovery areas (static records, found by the objects scan) and the areas payload
        self._areas: list[dict[str, Any]] = []
        self._areas_json = ""
        self._next_areas = 0.0
        self._shops = ShopReader()  # the level's vending machines (from the objects scan / spawn hook)
        self._next_shops = 0.0

    # region Level

    def tick(self, now: float) -> None:
        run = self._timings.run
        started = time.perf_counter()

        def due(next_at: float, every: float) -> bool:
            """A periodic task due: now, if the tick has room left (TICK_BUDGET) - or it's a whole period late."""
            return now >= next_at and (time.perf_counter() - started < TICK_BUDGET or now >= next_at + every)

        # A cutscene video: the game renders no frame while one plays - frames again after a gap: it's over
        # (or skipped). Frames can go on for a moment after its start (a fade): those don't end it.
        if self._video_at:
            if self._last_tick and now - self._last_tick > VIDEO_GAP:
                self._video_gap = True
            over = self._video_gap or (self._video_len is not None and now - self._video_at > self._video_len + VIDEO_SPARE)
            if over:
                log(f"cutscene video over after {now - self._video_at:.1f} s (frames stopped: {self._video_gap})")
                self._video_at, self._video_gap = 0.0, False
                self.hub.publish("cutscene", "{}")
        self._last_tick = now
        self._world_levels, self._levels_reread = None, False  # (_levels: read again when needed)
        if now >= self._next_level_check:
            self._next_level_check = now + LEVEL_CHECK_EVERY
            run("level", self._check_level)
        # the damage log: its hooks while a page is open (none: no work at all), what they caught published - a co-op
        # client's own (the host's never run there: damage_client.py)
        run("damage", self.damage.tick, self._level_key is not None and bool(self.hub.clients), self._client)
        if self._level_key is None:
            return
        if not self.hub.clients:  # no page open: only follow the level
            self._active = False
            return
        if not self._active:  # a page just connected: fresh objects and players now
            self._active = True
            if self.on_page is not None:  # (the mod: the game files' scan, once)
                self.on_page()
            self._next_scan = self._next_objects = self._next_players = self._next_missions = self._next_log = 0.0
            self._players_shown = False  # (the new page: the players at once, their cards following)
            self._log.dirty = self._log.defs_dirty = True  # the new page needs the log
            self._missions_json = self._areas_json = ""  # (the record channels: the Hub sends a new page everything)
            self._pools_sent = None
            self._shops.resend()
            self._next_shops = 0.0
        # At most one heavy task (scans / players) per tick: they'd add up into one hitch
        heavy = False
        if now >= self._next_scan:
            self._next_scan = now + SCAN_EVERY
            run("scan pickups", self._scan)
            heavy = True
        if now >= self._next_objects and not heavy:
            self._next_objects = now + OBJECTS_EVERY
            run("scan objects", self._scan_objects)
            self._next_missions = 0.0  # it (re)finds the mission tracker: read the markers now
            heavy = True
        run("state", self._publish_state, now)
        if self._incomplete and due(self._next_incomplete, INCOMPLETE_EVERY):  # built before their definition: again (not every 120 s)
            self._next_incomplete = now + INCOMPLETE_EVERY
            for key, ptr in list(self._incomplete.items()):
                if ptr() is None:  # gone meanwhile
                    del self._incomplete[key]
                else:
                    self._pending_records.setdefault(key, ptr)
        if self._pending_records:
            run("object records", self._build_pending_records)
        if self._lookups and not heavy:
            run("lookup " + self._lookups[0], self._lookup)
            heavy = True
        if (self._odds_queue or self._odds_job) and time.perf_counter() - started < TICK_BUDGET:
            run("loot odds", self._work_odds)
        if self._objects_dirty:
            self._objects_dirty = False
            run("objects", self._publish_objects)
        if (due(self._next_players, PLAYERS_EVERY) or (self._players_pending and now >= self._next_players)) and not heavy:
            self._next_players = now + PLAYERS_EVERY
            run("players", self._publish_players)
            heavy = True
        # The mission log's full pass: a slice per tick until it's done (never one long hitch)
        if self._missions_readable() and (self._log.in_cycle or (due(self._next_log, MISSION_LOG_EVERY) and not heavy)):
            if not self._log.in_cycle:
                self._next_log = now + MISSION_LOG_EVERY
            run("mission log", self._full_log)
        if due(self._next_missions, MISSIONS_EVERY):
            self._next_missions = now + MISSIONS_EVERY
            run("missions", self._publish_missions)
        if due(self._next_areas, AREAS_EVERY) and (self._areas or (self._level or {}).get("fog")):
            self._next_areas = now + AREAS_EVERY
            run("areas", self._publish_areas)
        if due(self._next_shops, SHOPS_EVERY) and not heavy:
            self._next_shops = now + SHOPS_EVERY
            run("shops", self._publish_shops, now)
        # (each its own slot: together they made a 15 ms tick)
        if self._unlooted and due(self._next_looted, LOOTED_EVERY):
            self._next_looted = now + LOOTED_EVERY
            run("looted", self._check_looted)
        if self._domes and due(self._next_domes, LOOTED_EVERY):
            self._next_domes = now + LOOTED_EVERY
            run("domes", self._check_domes)
        if self._damageable and due(self._next_health, LOOTED_EVERY):
            self._next_health = now + LOOTED_EVERY
            run("object health", self._check_health)
        if self._undiscovered and due(self._next_discovered, LOOTED_EVERY):
            self._next_discovered = now + LOOTED_EVERY
            run("discovered", self._check_discovered)

    def _check_level(self) -> None:
        wi = ENGINE.GetCurrentWorldInfo()
        if wi is None:
            return
        name = games.GAME.world.map_name(wi)
        key = games.GAME.world.level_key(wi, name)
        if key == self._level_key:
            return
        self._clear_contents()
        self._level_key = key
        with self._lock:
            self.level_id += 1
            level_id = self.level_id
        game_language()  # (read here, on the game thread: the level message carries it - the page's language)
        game_name = level_name(name)
        level: dict[str, Any] = {"id": level_id, "map": name, "name": game_name or pretty_map_name(name), "images": [],
                                 "rarity": try_(rarity_table, {}) or {}}  # the game's rarity colours
        if not game_name:
            level["raw"] = 1  # a made-up name (the page marks it)
        # its map: where it sits, how its images load - the game's own way (games.GAME.world.map_source, levelmap.py)
        source = games.GAME.world.map_source(wi, name)  # (None: no map for this level)
        if source is None:
            level["status"] = "none"
        else:
            level.update(status="loading", **source.placement)
        self._set_level(level)
        self.damage.level_changed(level["name"])  # (a mark in its log)
        if source is not None:
            threading.Thread(
                target=self._extract,
                args=(dict(level), name, source),
                name="helios_tracker map",
                daemon=True,
            ).start()
        # a co-op client's level challenge objects (Vault symbols) have no challenge, no number (not replicated): the map
        # packages' ones, matched by position (_placed_at - games.GAME.objects.discovered)
        if games.CHALLENGES in games.GAME.features and getattr(try_(lambda: wi.NetMode), "name", "") == "NM_Client":
            if (loader := try_(lambda: games.GAME.objects.placed_challenges(wi, name))) is not None:
                self._placed_loading = True
                threading.Thread(target=self._load_placed, args=(level_id, loader), name="helios_tracker challenges",
                                 daemon=True).start()

    def _load_placed(self, level_id: int, loader: Any) -> None:
        """Background thread: files only (the loader's: the map packages' level challenge objects)."""
        try:
            placed = loader()
        except Exception as ex:  # noqa: BLE001
            log_error("level challenge objects", ex)
            placed = []
        if self.level_id == level_id:
            self._placed = placed
            self._placed_loading = False
            log(f"level challenge objects placed in the map's packages: {len(placed)}")

    def _placed_at(self, io: Any) -> tuple[str, int] | None:
        """The map packages' level challenge object at this one's position (a co-op client's: _placed): (its challenge's
        path, its number), None if none is near."""
        if not self._placed:
            return None
        loc = io.Location
        near = min(self._placed, key=lambda p: (p[0] - loc.X) ** 2 + (p[1] - loc.Y) ** 2 + (p[2] - loc.Z) ** 2)
        if math.dist(near[:3], (loc.X, loc.Y, loc.Z)) > PLACED_UU:
            return None
        return near[4], near[3]

    def _set_level(self, level: dict[str, Any], keep_lv: bool = True) -> None:
        with self._lock:
            if level["id"] != self.level_id:
                return  # a newer level already
            if keep_lv and "lv" not in level and self._level and self._level.get("id") == level["id"] and "lv" in self._level:
                level = {**level, "lv": self._level["lv"]}  # (the map thread's copy predates the area's level)
            self._level = level
            self.hub.publish("level", json.dumps({**level, "game": games.GAME.key, "features": self.session_features(),
                                                  "version": ".".join(map(str, updater.RUNNING or ())),  # (Settings, Perf)
                                                  **({"lang": _language[0]} if _language and _language[0] else {})}))

    def session_features(self) -> list[str]:
        """The level message's features: the session's - the game's (games.GAME.features: what the mod's checks read) but
        those the player switched off (profiles.md)."""
        return sorted(games.GAME.features - self.off_features)

    def set_feature(self, name: str, on: bool) -> None:
        """A feature the player switched on / off (a mod option): the level message sent again if it changed (the same
        level id: the page resets nothing - data.js onLevel - it shows or hides what needs it)."""
        if (name not in self.off_features) == on:
            return
        if on:
            self.off_features.discard(name)
        else:
            self.off_features.add(name)
        if name == games.DAMAGE:
            self.damage.set_enabled(on)
        if self._level is not None:
            self._set_level(dict(self._level))

    def _damage_actor(self, actor: Any, identity: Any) -> dict[str, Any]:
        """The damage log's definition of an actor (damage.py: at the tick, once per id - again for a player's new pawn):
        its kind, name - the map's own (_pawn_info, the object's record) -, its map id ("m": the page opens its panel); a
        player's number in the game ("o": PRI.PlayerID - the server's, replicated: the same on every player's page, their
        colours by it - parts.js sourceColor)."""
        if actor is None:  # (a player without a pawn - dead, between levels -, an AI controller without one)
            pri = try_(lambda: identity.PlayerReplicationInfo)
            kind = "player" if self._is(identity, "PlayerController") else "other"
            return {"k": kind, **named(try_(lambda: str(pri.PlayerName), "") or "", str(identity.Class.Name)),
                    **_player_number(pri)}
        if self._is(actor, "Pawn") and self._is_seat(actor):  # (a vehicle's gun seat - a WillowWeaponPawn, no AI class:
            actor = self._seat_vehicle(actor) or actor   # its vehicle, as the map shows it - the user's log)
        address = actor._get_address()
        if self._is(actor, "Pawn"):
            me = try_(lambda: games.GAME.pawns.local(get_pc()))
            info = self._pawn_info(actor, me)
            out = {"k": info["k"], "n": info["n"], "m": info["i"]}
            for key in ("raw", "boss"):
                if key in info:
                    out[key] = info[key]
            if info["k"] in ("me", "player"):
                out.update(_player_number(player_info(actor)))
            return out
        if self._is(actor, "WillowInteractiveObject"):
            record = self._object_records.get((address, str(actor.Name)))
            name = ({"n": record["n"], **({"raw": 1} if record.get("raw") else {})} if record
                    else named("", def_name(try_(lambda: actor.InteractiveObjectDefinition)), str(actor.Class.Name)))
            return {"k": "object", **name, "m": f"{address:x}"}  # (its category: the page's - data.js objectCategory)
        return {"k": "other", **named("", str(actor.Class.Name))}

    def _damage_what(self, obj: Any) -> dict[str, Any]:
        """What dealt a hit, for the damage log: an item (a gun, a grenade...) by its name in the game and its item card's
        icon keys (inspector.card_keys: "wt" its type, "el" its element, "mf" its maker - the page shows those, the name
        in a tooltip), else its own object name - marked as a guess (a firing mode's explosion, a melee, a damage
        source's class). A definition (not an actor: a skill's behaviour, an effect...) also its path ("p", the tooltip's):
        its short name isn't unique (Behavior_CauseDamage_55 is a Nova shield's and the Oz kit's slam - presequel.md)."""
        if self._is(obj, "Inventory"):
            return {**named(try_(lambda: item_name(obj), "") or "", str(obj.Name)), **(try_(lambda: card_keys(obj), {}) or {})}
        out = named("", str(obj.Name))
        if not self._is(obj, "Actor") and (path := try_(lambda: str(obj._path_name()), "")):
            out["p"] = path
        return out

    def _damage_element(self, damage_type: Any) -> dict[str, Any]:
        """A hit's element, for the damage log: its definition's name, and as an item's (inspector.element_of - "el" its
        card frame, "eln" the game's name, "ecol" its colour), those it has."""
        return {"d": str(damage_type.Name), **(try_(lambda: element_of(damage_type), {}) or {})}

    def _extract(self, level: dict[str, Any], map_name: str, source: levelmap.MapSource) -> None:
        """Background thread: files only, no UObjects (the source's load)."""
        level_id = level["id"]
        try:
            result = source.load()
        except Exception as ex:  # noqa: BLE001
            log_error("map extraction", ex)
            level.update(status="error", error=f"{type(ex).__name__}: {ex}")
            self._set_level(level)
            return
        images, fog = result.images, result.fog
        level.update(result.placement)  # (what only the files tell: a map placed by its files - its center / upp)
        self.hub.set_images(level_id, [img.data for img in images] + ([fog.blob.data] if fog else []))
        if fog:  # the game's fog of war: its blob (the image after the map's) and where it goes, per area
            level["fog"] = {
                "url": f"/image/{level_id}/{len(images)}",
                "format": fog.blob.format,
                "width": fog.blob.width,
                "height": fog.blob.height,
                "bounds": fog.blob.bounds,
                "pieces": [[name.lower(), [round(v, 4) for v in matrix]] for name, matrix in fog.pieces],
            }
        level["images"] = [
            {
                "url": f"/image/{level_id}/{n}",
                "name": img.name,
                "format": img.format,
                "width": img.width,
                "height": img.height,
                "bounds": img.bounds,
                **({"crop": img.crop} if img.crop else {}),  # (a sub-image: the part of it drawn in bounds)
            }
            for n, img in enumerate(images)
        ]
        level["status"] = "ready" if images else "none"
        if not images:
            log(f"no map for {map_name}: {source.key}'s held no image")
        self._set_level(level)

    # endregion
    # region Contents

    def _cls(self, name: str) -> Any:
        if name not in self._classes:
            self._classes[name] = try_(lambda: unrealsdk.find_class(name))
        return self._classes[name]

    def _is(self, obj: Any, cls_name: str) -> bool:
        cls = self._cls(cls_name)
        return cls is not None and obj.Class._inherits(cls)

    def _is_seat(self, pawn: Any) -> bool:
        """A vehicle seat pawn (WillowWeaponPawn: a turret's gunner seat...): by class name up the
        chain, cached per class (by address, not its name: read per pawn per update)."""
        cls = pawn.Class
        key = cls._get_address()
        if (seat := self._seats.get(key)) is None:
            c, seat = cls, False
            while c is not None and not seat:
                seat = "WeaponPawn" in str(c.Name)
                c = try_(lambda c=c: c.SuperField)
            self._seats[key] = seat
        return seat

    @staticmethod
    def _in_vacuum(pawn: Any) -> bool:
        """A player in a vacuum (the Pre-Sequel): their pawn's VacuumComponent (an OzVacuumComponent) State VS_InVacuum -
        VS_InAir inside an air dome that's on (probe_dome_state.txt)."""
        state = try_(lambda: field(pawn, "VacuumComponent").State)
        return getattr(state, "name", state) == "VS_InVacuum"

    @staticmethod
    def _oxygen(pawn: Any) -> tuple[float, float] | None:
        """A player's oxygen (the Pre-Sequel's Oz meter): (current, max) from the pawn's OxygenPool, else their
        replicated one (PlayerReplicationInfo.OxygenPool: a co-op client's view of the others) - a pool reference
        whose Data (OzOxygenResourcePool) has CurrentValue / MaxValue (probe_tps2.txt: 100 / 100). None without
        one (BL2) or a max of 0."""
        for ref in (try_(lambda: field(pawn, "OxygenPool")), try_(lambda: field(field(pawn, "PlayerReplicationInfo"), "OxygenPool"))):
            data = try_(lambda r=ref: r.Data) if ref is not None else None
            top = try_(lambda d=data: float(d.MaxValue), 0.0) if data is not None else 0.0
            if top > 0:
                return try_(lambda d=data: float(d.CurrentValue), 0.0), top
        return None

    @staticmethod
    def _boost(vehicle: Any, world_now: float) -> list[float] | None:
        """A vehicle's boost (nitro) meter: [left, max] from its AfterburnerPool (probe_vehicle.txt:
        a resource pool next to its HealthPool) - the pool's CurrentValue and MaxValue (else
        BaseMaxValue). None without one (or an empty max).
        Refilling (not boosting, not full): a third value, the seconds until full - it refills like a
        shield (probe_boost.txt): OnIdleRegenerationDelay (5 s) after PoolIdleDelayStartTime (world
        time: when the boost stopped), then OnIdleRegenerationRate per second (20)."""
        pool = try_(lambda: field(vehicle, "AfterburnerPool").Data)
        if pool is None:
            return None
        cur = try_(lambda: float(pool.CurrentValue))
        top = try_(lambda: float(pool.MaxValue), 0.0) or try_(lambda: float(pool.BaseMaxValue), 0.0)
        if cur is None or not top:
            return None
        out = [round(cur, 1), round(top, 1)]
        rate = try_(lambda: float(pool.OnIdleRegenerationRate), 0.0)
        if cur < top and rate > 0 and not try_(lambda: field(vehicle, "AfterburnerEngaged"), False):
            wait = try_(lambda: float(pool.PoolIdleDelayStartTime) + float(pool.OnIdleRegenerationDelay) - world_now, 0.0)
            out.append(round(max(0.0, wait) + (top - cur) / rate, 1))
        return out

    def _seat_vehicle(self, seat: Any) -> Any:
        """The vehicle a seat pawn belongs to (a player on a turret: DrivenVehicle is the seat, which
        isn't on the map - its vehicle is): UE3's links, first that's a WillowVehicle - the seat's
        MyVehicle, what it's attached to (Base), its Owner. Property reads; None if none is."""
        for name in ("MyVehicle", "Base", "Owner"):
            v = try_(lambda n=name: field(seat, n))
            if v is not None and try_(lambda v=v: self._is(v, "WillowVehicle") and not self._is_seat(v), False):
                return v
        return None

    def _in_world(self, actor: Any) -> bool:
        """Placed/spawned in one of the world's levels (not a template or a default object, not a level loaded outside
        the world), and not being destroyed."""
        outer = actor.Outer
        return (
            not actor.Name.startswith("Default__")
            and outer is not None
            and outer.Class.Name == "Level"
            and self._world_level(outer._get_address())
            and not actor.bDeleteMe
        )

    def _world_level(self, address: int) -> bool:
        """Whether a level (its address) is one of the world's (_levels). Not in them: read again, once per tick - a
        sublevel streamed in since they were read has its objects' PostBeginPlay hooks (object_spawned) before the
        next tick, and an object turned away there waits for the next objects scan (OBJECTS_EVERY)."""
        if address in self._levels():
            return True
        if self._levels_reread:
            return False
        self._levels_reread = True
        self._world_levels = None
        return address in self._levels()

    def _levels(self) -> set[int]:
        """The world's levels (addresses): the persistent one and its streaming levels' loaded ones - the levels actors
        are part of. A level can be loaded outside them: Loot Midget World (a text mod) makes other maps' persistent
        levels secondary maps of every map (its LevelList merges: Three Horns - Divide loads tundraexpress_p...), their
        actors in memory but never set up - a function called on one crashes the game (tundraexpress_p's
        WillowInteractiveObject_19, GetTargetName: probe_lmw_levels.py, a breadcrumb log; proven held:
        probe_lmw_prove.py). Read once per tick (levels stream in and out between them; a few reads per sublevel)."""
        if self._world_levels is None:
            wi = ENGINE.GetCurrentWorldInfo()
            self._world_levels = {wi.Outer._get_address()} | {
                level._get_address() for s in field(wi, "StreamingLevels")
                if s is not None and (level := field(s, "LoadedLevel")) is not None}
        return self._world_levels

    def _scan(self) -> None:
        """Every SCAN_EVERY: the pickups (their positions are read per tick)."""
        self._pickups = {
            p._get_address(): WeakPointer(p)
            for p in unrealsdk.find_all("WillowPickup", exact=False)
            if try_(lambda p=p: self._in_world(p), False)
        }
        # a pawn's name / allegiance / level can change: its description re-resolved - a few per tick
        # (INFO_REFRESH_PER_TICK), not all on the next one; a pickup's never changes (refreshing them: 2-8 ms a tick)
        self._stale_info = [a for a in self._info if a not in self._pickups]
        self._resting = {k: v for k, v in self._resting.items() if k in self._pickups}  # (gone since: forgotten)
        self._pickup_retry = {k: v for k, v in self._pickup_retry.items() if k in self._pickups}

    def movie_started(self, pc: Any, name: str, no_skip: bool) -> None:
        """From the ClientPlayBinkMovie hook: a cutscene video starts on this PC (probe_cutscene_watch.txt:
        ClientPlayBinkMovie(MovieName='Orchid_Intro'), then not one frame for its 65 s - the collector, run
        from the frames, is silent meanwhile). Tells the page now, with its length (the file's) and start
        (epoch s: a page opened meanwhile counts from it); the first frame after it clears it (tick).
        Another player's controller (the host sends them theirs): not this PC's video, ignored."""
        me = get_pc(possibly_loading=True)
        if me is None or try_(lambda: pc._get_address() != me._get_address(), True):
            log(f"cutscene video {name!r} on another controller ({try_(lambda: pc.Name)}, ours: {try_(lambda: me.Name)}): ignored")
            return
        self._video_at, self._video_gap = time.monotonic(), False
        self._video_len = length = try_(lambda: movie_length(name))
        log(f"cutscene video {name!r}: {length} s" + (" (can't be skipped)" if no_skip else ""))
        self.hub.publish("cutscene", json.dumps({"video": name, "name": name, "len": length, "at": round(time.time(), 2),
                                                 **({"noskip": 1} if no_skip else {})}))

    def _check_scene(self, pc: Any, wi: Any, now: float) -> None:
        """An in-engine cutscene on this PC (a forced scene, no video): the level script's cinematic mode
        (probe_cutscene_watch.txt: SetCinematicMode(bKismetSetCinematicMode=True) -> bCinematicMode and
        bKismetEnabledCinematicMode, the camera on a CameraActor; a cinematic mode not from the script - after
        a video, a respawn - doesn't count). A video's own cinematic mode: the video's (movie_started).
        Backgrounds are one too: the main menu's (the menu map's script, its Matinee = GRI.MenuMatinee - seen
        as a 1:40 "cutscene") and the character creation's idle (30.3 s, after the new game's intro): never
        one - no character in the world yet (a real cutscene has the player's pawn, hidden), or a menu open.
        Elapsed: counted here from its start (not a Matinee's Position: a scene plays several at once, some
        started before it - seen: a 30 s one found 13.9 s in, then another 19.6 s in - the bar jumped), not
        while paused (the game: WorldInfo.Pauser; its longest Matinee's Position not moving). Its length:
        elapsed + the most any of its Matinees still has to play (_matinees_left, every SCENE_RECHECK) - it can
        grow (a later shot), elapsed never jumps; no Matinee: none (the page counts up). Sent on its start,
        a pause / resume, a length changing by over a second, the page's count drifting (SCENE_DRIFT)."""
        if self._video_at:
            return
        pawn = try_(lambda: games.GAME.pawns.local(pc)) or try_(lambda: field(pc, "Pawn"))
        background = (str((self._level or {}).get("map", "")).lower() == "menumap" or pawn is None
                      or try_(lambda: self._in_menu(pawn), False))
        on = not background and try_(lambda: bool(field(pc, "bCinematicMode")) and bool(field(pc, "bKismetEnabledCinematicMode")), False)
        if not on:
            if self._scene is not None:
                log(f"in-engine cutscene over after {self._scene['played']:.1f} s")
                self._scene = None
                self.hub.publish("cutscene", "{}")
            return
        scene = self._scene
        if scene is None:
            scene = self._scene = {"played": 0.0, "t": now, "len": None, "next": 0.0, "seq": None, "pos": None,
                                   "moved": now, "sent": None, "name": ""}
        # Paused: the game, or its Matinee still playing but not moving; else this tick's time counted
        seq = scene["seq"]() if scene["seq"] is not None else None
        pos = try_(lambda: float(seq.Position)) if seq is not None and try_(lambda: bool(seq.bIsPlaying), False) else None
        if pos is not None and pos != scene["pos"]:
            scene["pos"], scene["moved"] = pos, now
        paused = try_(lambda: games.GAME.world.paused(wi), False) or (pos is not None and now - scene["moved"] > 0.3)
        if not paused:
            scene["played"] += now - scene["t"]
        scene["t"] = now
        if now >= scene["next"]:  # its Matinees: how long the longest still plays, on top of elapsed
            scene["next"] = now + SCENE_RECHECK
            found = try_(self._matinees_left)
            if found:
                seq, left, pos = found
                scene["len"] = scene["played"] + left
                if scene["seq"] is None or scene["seq"]() is not seq:
                    scene["seq"], scene["pos"], scene["moved"] = WeakPointer(seq), pos, now
                    scene["name"] = try_(lambda: self._matinee_name(seq), "") or ""
                    log(f"in-engine cutscene {scene['name']!r}: {scene['len']:.1f} s ({scene['played']:.1f} s in;"
                        f" {seq.Name}: {left:.1f} s left)")
            elif scene["len"] is not None and scene["played"] >= scene["len"]:
                scene["len"] = None  # (past every Matinee: counted up)
        at, length, sent = time.time() - scene["played"], scene["len"], scene["sent"]
        if (sent is None or sent["paused"] != paused or (length is None) != (sent["len"] is None) or sent["name"] != scene["name"]
                or (length is not None and abs(length - sent["len"]) > 1.0) or (not paused and abs(at - sent["at"]) > SCENE_DRIFT)):
            scene["sent"] = {"paused": paused, "at": at, "len": length, "name": scene["name"]}
            self.hub.publish("cutscene", json.dumps({"scene": 1, "len": round(length, 1) if length else None, "at": round(at, 2),
                                                     **({"name": scene["name"]} if scene["name"] else {}),
                                                     **({"paused": 1, "pos": round(scene["played"], 2)} if paused else {})}))

    @staticmethod
    def _matinee_name(seq: Any) -> str:
        """What a cutscene's Matinee is called: its comment in the level's script (ObjComment, if the
        designers wrote one), else where it is in the script (its sequence's name + its own:
        "Main_Sequence.SeqAct_Interp_1"). Identifiers, not game text (the game shows none)."""
        comment = str(try_(lambda: seq.ObjComment, "") or "").strip()
        if comment:
            return comment
        outer = try_(lambda: str(seq.Outer.Name), "")
        return f"{outer}.{seq.Name}" if outer else str(seq.Name)

    def _matinees_left(self) -> tuple[Any, float, float] | None:
        """The Matinees playing now (SeqAct_Interp: playing, not looping - the day / night cycle's is,
        WillowSeqAct_DayNightCycle, left out, and the menu's background, GRI.MenuMatinee), with the InterpData
        plugged into them (a variable: its InterpLength, s): the one with the most left to play -> (it, s left
        over its PlayRate, its Position), or None. The level's Matinees: found once per level (a find_all),
        then only read."""
        level_id = self.level_id
        if self._interps is None or self._interps[0] != level_id:
            self._interps = (level_id, [WeakPointer(s) for s in unrealsdk.find_all("SeqAct_Interp", exact=False)
                                        if not s.Name.startswith("Default__") and "DayNight" not in str(s.Class.Name)])
        menu = try_(lambda: ENGINE.GetCurrentWorldInfo().GRI.MenuMatinee)
        menu_addr = try_(lambda: menu._get_address()) if menu is not None else None
        best = None
        for ptr in self._interps[1]:
            seq = ptr()
            if seq is None or not try_(lambda s=seq: bool(s.bIsPlaying) and not bool(s.bLooping), False):
                continue
            if menu_addr is not None and try_(lambda s=seq: s._get_address() == menu_addr, False):
                continue
            length = max((try_(lambda v=v: float(v.InterpLength), 0.0)
                          for link in try_(lambda s=seq: list(s.VariableLinks), []) or []
                          for v in try_(lambda k=link: list(k.LinkedVariables), []) or [] if v is not None), default=0.0)
            rate = try_(lambda s=seq: float(s.PlayRate), 1.0) or 1.0
            pos = try_(lambda s=seq: float(s.Position), 0.0)
            left = (length - pos) / rate
            if length > 0 and left > 0 and (best is None or left > best[1]):
                best = (seq, left, pos)
        return best

    def pickup_spawned(self, pickup: Any) -> None:
        """From the WillowPickup:PostBeginPlay hook: a new pickup (loot drop...), no scan needed. What was kept for its
        address (an earlier pickup's, picked up since - an address reused): forgotten."""
        addr = pickup._get_address()
        self._info.pop(addr, None)
        self._resting.pop(addr, None)
        self._pickup_retry.pop(addr, None)
        if self._level_key is not None and self.hub.clients:
            if not self._hook_seen:
                self._hook_seen = True
                log("pickup spawn hook works (first new pickup seen)")
            self._pickups[pickup._get_address()] = WeakPointer(pickup)

    def _scan_objects(self) -> None:
        """Every OBJECTS_EVERY: interactive objects (static: records built once per level) and the
        mission tracker."""
        objects = {}
        records = self._object_records
        t0 = time.perf_counter()  # (the slow report's breakdown: its parts below)
        # the host's live designer attributes (common gear's weight modifier...): changed - the containers' odds again
        odds_changed = try_(lambda: lootodds.refresh(ENGINE.GetCurrentWorldInfo()), False)
        t_odds = time.perf_counter()
        found = list(unrealsdk.find_all("WillowInteractiveObject", exact=False))
        t_find = time.perf_counter()
        shops_s = sight_s = 0.0
        for io in found:
            try:
                key = (io._get_address(), str(io.Name))
                t_shops = time.perf_counter()
                if self._in_world(io):
                    self._shops.note(io)
                shops_s += time.perf_counter() - t_shops
                if key not in records or key in self._incomplete:  # new / built too early: (again) later, a few per tick
                    self._pending_records.setdefault(key, WeakPointer(io))
                    if key not in records:
                        continue
                t_sight = time.perf_counter()
                visible = (record := records[key]) is not None and not Collector._out_of_sight(io) and not io.bDeleteMe
                sight_s += time.perf_counter() - t_sight
                if visible:
                    objects[key] = record
                    if record.get("lootable") and not record.get("looted"):
                        self._unlooted.setdefault(key, WeakPointer(io))
                    if "dome" in record:
                        self._domes.setdefault(key, WeakPointer(io))
                    if "m" in record:
                        self._damageable.setdefault(key, WeakPointer(io))
                    if record.get("lc") and not record.get("found"):
                        self._undiscovered.setdefault(key, WeakPointer(io))
                    if odds_changed and "odds" in record:  # (worked out again a few ms per tick: 107 ms in this loop once)
                        self._odds_queue[key] = WeakPointer(io)
            except Exception as ex:  # noqa: BLE001
                log_error("interactive object", ex)
        self._objects = objects
        t_loop = time.perf_counter()
        # the level's other actors: one find_all per tick after this one (all in the first scan's tick: 95 ms)
        wi = ENGINE.GetCurrentWorldInfo()
        self._client = getattr(try_(lambda: wi.NetMode), "name", "") == "NM_Client"
        # the mission markers' actors, each game's (name -> class)
        self._actor_classes = games.GAME.missions.level_lookups(self._client)
        self._lookups = [name for name, wanted in (
            ("tracker", self._tracker is None or self._tracker() is None),  # (one per game: only again if gone)
            *((name, True) for name in self._actor_classes),
            ("areas", not self._areas_found and games.DISCOVERY in games.GAME.features),  # (placed, never moved: once)
        ) if wanted]
        self._publish_objects()
        t_end = time.perf_counter()
        if DIAGNOSTICS and (t_end - t0) * 1000 > SLOW_MS:  # slow: which part (and how many objects) - debug only
            loop_s = t_loop - t_find
            for part, part_s in (("odds", t_odds - t0), ("find", t_find - t_odds), ("shops", shops_s), ("sight", sight_s),
                                 ("loop rest", loop_s - shops_s - sight_s), ("publish", t_end - t_loop)):
                if part_s * 1000 > 1.0:
                    self._timings.add("scan objects." + part, part_s * 1000)
            self._timings.size("objects", len(found))

    def _lookup(self) -> None:
        """The next of the level's actors to look up (after an objects scan: one find_all per tick)."""
        name = self._lookups.pop(0)
        if name == "tracker":
            self._tracker = next(
                (WeakPointer(t) for t in unrealsdk.find_all("MissionTracker", exact=False) if not t.Name.startswith("Default__")),
                None,
            )
            self._next_missions = 0.0  # (found: the markers read now)
        elif name == "areas":
            self._areas_found = True
            self._areas = [a for w in unrealsdk.find_all("WorldDiscoveryArea", exact=False)
                           if (a := try_(lambda w=w: self._area_record(w) if self._in_world(w) else None))]
            self._next_areas = 0.0
        elif (cls := self._actor_classes.get(name)) is not None:  # (the markers' actors: a new list - the profile's
            # indexes of it are rebuilt)
            self._actors[name] = [WeakPointer(a) for a in unrealsdk.find_all(cls, exact=False)
                                  if try_(lambda a=a: self._in_world(a), False)]

    def _queue_odds(self, key: tuple[int, str], io: Any, record: dict[str, Any] | None) -> None:
        """A container record without its odds yet: they're worked out a few ms per tick (_work_odds)."""
        if record is not None and record.get("lootable") and "odds" not in record:
            self._odds_queue.setdefault(key, WeakPointer(io))

    def _work_odds(self) -> None:
        """Containers' loot odds, ODDS_SECONDS per tick: the job under way a step at a time (lootodds.odds_job), the
        next queued one when it's done - its record updated then (the page gets them a moment after the container)."""
        deadline = time.perf_counter() + ODDS_SECONDS
        while time.perf_counter() < deadline:
            if self._odds_job is None:
                if not self._odds_queue:
                    return
                key, ptr = next(iter(self._odds_queue.items()))
                del self._odds_queue[key]
                io = ptr()
                if io is None or self._object_records.get(key) is None:
                    continue
                balance = try_(lambda io=io: field(field(io, "BalanceDefinitionState"), "BalanceDefinition"))
                self._odds_job = (key, ptr, lootodds.odds_job(io, balance))
            key, ptr, job = self._odds_job
            try:
                next(job)
            except StopIteration as done:
                self._odds_job = None
                record = self._object_records.get(key)
                if done.value is None:  # (the live values changed meanwhile: again)
                    self._odds_queue[key] = ptr
                elif done.value and record is not None:
                    record["odds"] = done.value  # in place: the published list holds this dict
                    self._objects_dirty = True
            except Exception as ex:  # noqa: BLE001
                self._odds_job = None
                log_error("loot odds", ex)

    @staticmethod
    def _area_record(area: Any) -> dict[str, Any]:
        """A discovery area (probe_discovery.txt: WorldDiscoveryArea, a handful per level): its short
        name (the key pc.DiscoveredWorldAreas uses: CustomName if bUseCustomName, else
        DefaultWorldAreaShortName - 'SOUTHERNSHELF_PWDA_4'), the game's name for it (WorldAreaDisplayName,
        'Wreck Of The Ice Sickle' - the game's way: games.GAME.world.area_name; empty for bForFogOfWarOnly ones: they
        only clear the map's fog),
        where and how big (DetectionRadius, uu)."""
        key = str(area.CustomName) if area.bUseCustomName else str(area.DefaultWorldAreaShortName)
        loc = area.Location
        name = games.GAME.world.area_name(area).strip()
        return {"k": key.lower(), "x": round(loc.X), "y": round(loc.Y), "z": round(loc.Z), "r": round(area.DetectionRadius),
                **({"n": name} if name and not area.bForFogOfWarOnly else {})}

    def _publish_areas(self) -> None:
        """The level's areas with the ones this player discovered: those in pc.DiscoveredWorldAreas[]
        ({DiscoveryName, HasBeenUncovered} - being listed is what counts: probe_fog.txt, every entry
        HasBeenUncovered False, Glacial's too though fully explored; Southern Shelf: the 5 areas visited
        listed, the one not reached absent). A map in pc.FullyExploredAreas: all of it. On change."""
        pc = get_pc(possibly_loading=True)
        if pc is None:
            return
        found = {str(e.DiscoveryName).lower() for e in try_(lambda: list(pc.DiscoveredWorldAreas), []) or []}
        level = self._level or {}
        full = str(level.get("map", "")).lower() in {str(m).lower() for m in try_(lambda: list(pc.FullyExploredAreas), []) or []}
        areas = [{**a, **({"u": 1} if full or a["k"] in found else {})} for a in self._areas]
        # the fog pieces of the areas discovered, by name: whether their actor is loaded or not (a streamed
        # sublevel's: "SAGE_UNDERGROUND_DYNAMICWDA_5")
        seen = sorted(n for n, _ in (level.get("fog") or {}).get("pieces", []) if n in found)
        areas_json = json.dumps({"level": self.level_id, "areas": areas, "seen": seen, **({"full": 1} if full else {})},
                                separators=(",", ":"))
        if areas_json != self._areas_json:
            self._areas_json = areas_json
            self.hub.publish("areas", areas_json)

    def _build_pending_records(self) -> None:
        """The records of objects a scan found, within RECORDS_SECONDS per tick; shown as they're built."""
        deadline = time.perf_counter() + RECORDS_SECONDS
        records = self._object_records
        while self._pending_records and time.perf_counter() < deadline:
            key, ptr = next(iter(self._pending_records.items()))
            del self._pending_records[key]
            io = ptr()
            if io is None or (key in records and key not in self._incomplete):
                continue
            try:
                built_at = time.perf_counter()
                records[key] = self._object_record(io, self._client) if self._in_world(io) else None
                self._queue_odds(key, io, records[key])
                if DIAGNOSTICS and (ms := (time.perf_counter() - built_at) * 1000) > RECORD_SLOW_MS:  # (why - debug only)
                    for name, part_s in _record_parts.items():
                        if part_s * 1000 > 1.0:
                            self._timings.add("object records." + name, part_s * 1000)
                    if ms > RECORD_NAMED_MS and records[key] is not None:
                        self._timings.add(f"object record {records[key].get('d') or '?'}", ms)
                self._note_incomplete(key, io)
                self._note_giver(key[0], io, try_(lambda io=io: games.GAME.objects.directives(io), []))
                if (record := records[key]) is not None and not Collector._out_of_sight(io) and not io.bDeleteMe:
                    self._objects[key] = record
                    self._objects_dirty = True
                    if record.get("lootable") and not record.get("looted"):
                        self._unlooted.setdefault(key, WeakPointer(io))
                    if "dome" in record:
                        self._domes.setdefault(key, WeakPointer(io))
                    if "m" in record:
                        self._damageable.setdefault(key, WeakPointer(io))
                    if record.get("lc") and not record.get("found"):
                        self._undiscovered.setdefault(key, WeakPointer(io))
            except Exception as ex:  # noqa: BLE001
                log_error("interactive object", ex)

    def _publish_shops(self, now: float) -> None:
        """The vending machines' stock (when it changed) and the restock timer (when the page's count drifted)."""
        stock, timer = self._shops.read(ENGINE.GetCurrentWorldInfo(), get_pc(), self.level_id, self._client, now)
        if self._shops.pending:
            self._next_shops = now + SHOPS_RETRY
        if stock is not None:  # (a sale: only that machine goes out)
            payload = json.loads(stock)
            self.hub.publish_records("shops", "machines", payload.pop("machines"), payload)
        if timer is not None:
            self.hub.publish("shoptimer", timer)

    def _publish_objects(self) -> None:
        objects = list(self._objects.values())
        # the pools the containers' odds reach (lootodds.POOLS: static, only ever grows) - before the objects, so the
        # page has them when it shows an object's odds; sent again only when new ones came
        if (lootodds.version, len(lootodds.POOLS)) != self._pools_sent:
            self._pools_sent = (lootodds.version, len(lootodds.POOLS))
            self.hub.publish("lootpools", json.dumps({"pools": lootodds.POOLS}, separators=(",", ":")))
        self.hub.publish_records("objects", "objects", objects, {"level": self.level_id})  # (only what changed goes out)

    # From hooks (game thread): objects that spawn / get their balance (display name) / go away after
    # the level loaded - e.g. hazards spawned when an area activates. Before the level is known, or
    # with no page open, they're left to the next scan.

    @staticmethod
    def _out_of_sight(io: Any) -> bool:
        """Not in the game's world: hidden (bHidden), or every mesh it has hidden in game (its components' HiddenGame) -
        an object switched off by its behaviours (Behavior_ChangeVisibility): a mission's object picked up, its mesh
        hidden, the actor not (probe_bl1_mission_objects.txt: T.K.'s Food - the page still showed it).
        An object without a mesh: as its actor."""
        if field(io, "bHidden"):
            return True
        # (util.field: the by-name reads were 15-24 us each - every object of every scan: 12-32 ms)
        meshes = [c for c in try_(lambda: list(field(io, "Components")), []) or []
                  if c is not None and str(c.Class.Name).endswith("MeshComponent")]
        return bool(meshes) and all(try_(lambda c=c: bool(field(c, "HiddenGame")), False) for c in meshes)

    def object_spawned(self, io: Any) -> None:
        if self._level_key is None or not self.hub.clients or not self._in_world(io):
            return
        key = (io._get_address(), str(io.Name))
        self._object_records[key] = record = self._object_record(io, self._client)
        self._queue_odds(key, io, record)
        self._note_incomplete(key, io)
        self._note_giver(key[0], io, try_(lambda: games.GAME.objects.directives(io), []))
        self._shops.note(io)
        if not Collector._out_of_sight(io):
            self._objects[key] = record
            self._objects_dirty = True
            if record.get("lootable") and not record.get("looted"):
                self._unlooted[key] = WeakPointer(io)
            if "dome" in record:
                self._domes[key] = WeakPointer(io)
            if "m" in record:
                self._damageable[key] = WeakPointer(io)
            if record.get("lc") and not record.get("found"):
                self._undiscovered[key] = WeakPointer(io)

    def _note_incomplete(self, key: tuple[int, str], io: Any) -> None:
        """A record built before the object had its definition (it arrives a moment after the object
        - a co-op client, the host too after a level load): "Interactive Object ?", in "Other", not a
        container - retried every INCOMPLETE_EVERY until it has one (the full objects scan is only every
        OBJECTS_EVERY, 120 s: the first version waited for it - "2 min to sync")."""
        if try_(lambda: io.InteractiveObjectDefinition) is None:
            self._incomplete[key] = WeakPointer(io)
        else:
            self._incomplete.pop(key, None)

    def _note_giver(self, key: int, actor: Any, entries: list[Any]) -> None:
        """An NPC's / object's missions it gives / takes back ({MissionDefinition, bBeginsMission, bEndsMission} - an NPC's
        MissionDirectives' MissionDirectives, an interactive object's: games.GAME.objects.directives - the bounty board,
        probe_bounty.txt; static): kept for the quest-giver markers (_npc_givers)."""
        directives = [(d.MissionDefinition, bool(d.bBeginsMission), bool(d.bEndsMission))
                      for d in entries or [] if try_(lambda d=d: d.MissionDefinition) is not None]
        if directives:
            self._givers[key] = (WeakPointer(actor), directives)
        else:
            self._givers.pop(key, None)

    def object_destroyed(self, io: Any) -> None:
        key = (io._get_address(), str(io.Name))
        self._givers.pop(key[0], None)
        self._shops.forget(key)
        self._incomplete.pop(key, None)
        self._object_records.pop(key, None)
        self._unlooted.pop(key, None)
        if self._objects.pop(key, None) is not None:
            self._objects_dirty = True

    def object_usability_changed(self, io: Any) -> None:
        """From the SetUsability / Behavior_ChangeUsability hooks: opening a container turns its use
        off right away (the "opened" animation state only follows) - a lootable container that was
        usable and no longer is: looted now, no waiting for the round robin."""
        key = (io._get_address(), str(io.Name))
        record = self._object_records.get(key)
        if record is None or not record.get("lootable") or record.get("looted") or not record.get("usable"):
            return
        if not self._usability_hook_seen:
            self._usability_hook_seen = True
            log("usability hook works (first container use change seen)")
        if not try_(lambda: io.bCanBeUsed[0], 1):
            record["looted"] = 1
            self._unlooted.pop(key, None)
            self._objects_dirty = True  # published on the next tick

    def _check_looted(self) -> None:
        """Containers opened since: flagged looted (the page shows them in their own layer)."""
        changed = False
        for key in list(self._unlooted)[:LOOTED_PER_PASS_CLIENT if self._client else LOOTED_PER_PASS]:
            io = self._unlooted.pop(key)()
            record = self._object_records.get(key)
            if io is None or record is None:
                continue
            if self._is_looted(io, self._client):
                record["looted"] = 1  # in place: the published list holds this dict
                changed = True
            else:
                self._unlooted[key] = WeakPointer(io)  # to the back of the queue
        if changed:
            self._publish_objects()

    def _check_domes(self) -> None:
        """The air domes switched on / off since (their generator's button): their record's "dome" updated."""
        changed = False
        for key, pointer in list(self._domes.items()):
            io, record = pointer(), self._object_records.get(key)
            if io is None or record is None:
                self._domes.pop(key, None)
                continue
            if (dome := try_(lambda io=io: games.GAME.objects.dome(io))) is not None and dome != record.get("dome"):
                record["dome"] = dome  # in place: the published list holds this dict
                changed = True
        if changed:
            self._publish_objects()

    def _check_discovered(self) -> None:
        """Level challenge objects (Vault symbols) this player discovered since: "found" 1 (games.GAME.objects.discovered -
        known since: 0). Unknown (None) once a client's placed ones are loaded: never known - not re-read (the treasure
        chests: a Behavior_DiscoverLevelChallengeObject too, no challenge)."""
        changed = False
        ctrl = get_pc()
        for key, pointer in list(self._undiscovered.items()):
            io, record = pointer(), self._object_records.get(key)
            if io is None or record is None:
                self._undiscovered.pop(key, None)
                continue
            found = try_(lambda io=io: games.GAME.objects.discovered(io, ctrl, self._placed_at(io)))
            if found is None and not self._placed_loading:
                self._undiscovered.pop(key, None)
            if found is None or int(found) == record.get("found"):
                continue
            record["found"] = int(found)  # in place: the published list holds this dict
            changed = True
            if found:
                self._undiscovered.pop(key, None)  # (never undone)
        if changed:
            self._publish_objects()

    def _check_health(self) -> None:
        """Objects with health (barrels...): their health now ("h" - hurt, it goes down), and killed ("kd": an exploded
        barrel stays, its wreck at 0 health - the page leaves it out)."""
        changed = False
        for key, pointer in list(self._damageable.items()):
            io, record = pointer(), self._object_records.get(key)
            if io is None or record is None:
                self._damageable.pop(key, None)
                continue
            if (health := Collector._health(io)) is not None and health[0] != record.get("h"):
                record["h"] = health[0]  # in place: the published list holds this dict
                changed = True
            # its element's icon: the frame learned since (a fire weapon seen: "fire" for Incindiary - inspector.py)
            if (enum := record.get("et")) and (frame := element_frame(enum)) and frame != record.get("el"):
                record["el"] = frame
                changed = True
            if record.get("plant"):
                continue  # (an elemental plant shot empty recharges: followed on, never "kd" - the page dims it at 0)
            if not record.get("kd") and Collector._killed(io, record):
                record["kd"] = 1
                self._damageable.pop(key, None)  # (nothing more to follow)
                changed = True
        if changed:
            self._publish_objects()

    @staticmethod
    def _killed(io: Any, record: dict[str, Any]) -> bool:
        """An object with health killed: its bHasBeenKilled (WillowInteractiveObject's), or its health down to 0 (an
        exploded barrel: its object stays - its wreck, another model - at 0)."""
        return bool(try_(lambda: io.bHasBeenKilled, False)) or ("m" in record and record.get("h", 1) <= 0)

    @staticmethod
    def _health(io: Any) -> tuple[float, float] | None:
        """An interactive object's (health, max) for the page (_vital / _vital_max) - its Health / MaxHealth (both
        games: WillowInteractiveObject's), when its definition can take damage (bCanTakeDirectDamage /
        bCanTakeRadiusDamage) and its max is above 0; else None."""
        definition = try_(lambda: io.InteractiveObjectDefinition)
        if definition is None or not (try_(lambda: bool(definition.bCanTakeDirectDamage), False)
                                      or try_(lambda: bool(definition.bCanTakeRadiusDamage), False)):
            return None
        top = try_(lambda: float(io.MaxHealth), 0.0)
        if top <= 0:
            return None
        return _vital(try_(lambda: float(io.Health), 0.0)), _vital_max(top)

    @staticmethod
    def _is_looted(io: Any, client: bool = False) -> bool:
        """A container looted - each game's test (games.GAME.objects.is_looted)."""
        return bool(try_(lambda: games.GAME.objects.is_looted(io, client), False))

    @staticmethod
    def _lootable(io: Any, balance: Any) -> bool:
        """Has loot: its own Loot configurations, or its balance's default loot / loot lists."""
        return bool(
            try_(lambda: len(io.Loot), 0)
            or (balance is not None and (try_(lambda: len(balance.DefaultLoot), 0)
                                         or try_(lambda: len(balance.DefaultIncludedLootLists), 0))),
        )

    @staticmethod
    def _object_record(io: Any, client: bool = False) -> dict[str, Any]:
        _record_parts.clear()
        mark = time.perf_counter()

        def part(name: str) -> None:  # (the time since the last mark: this part's)
            nonlocal mark
            now = time.perf_counter()
            _record_parts[name] = _record_parts.get(name, 0.0) + now - mark
            mark = now

        loc = io.Location
        definition = try_(lambda: io.InteractiveObjectDefinition)
        # The game's name for it, in the game's language (e.g. "Incendiary Barrel"): a map exit's where it leads (a
        # LevelTravelStation's "Exit to Frostburn Canyon" - games.GAME.objects.exit; its map header only "Map Exit": the user), the
        # balance's DefaultDisplayName, else its definition's StatusMenuMapInfoBoxHeader (what the game's map shows on
        # hover: the Pre-Sequel's "Oxygen Source", "Air Dome Generator" - no balance name, no target name), else what
        # targeting it shows
        balance = try_(lambda: io.BalanceDefinitionState.BalanceDefinition)
        # (each read its own part - the slow report's breakdown: a record's names took 22 ms)
        exit_name, exit_area = try_(lambda: games.GAME.objects.exit(io), ("", "")) or ("", "")
        display = exit_name
        part("name.exit")
        if not display:
            display = try_(lambda: str(balance.DefaultDisplayName), "")
            part("name.balance")
        if not display and definition is not None:
            display = try_(lambda: str(definition.StatusMenuMapInfoBoxHeader), "")
            part("name.header")
        if not display:
            if definition is None:
                display = call_str(io.GetTargetName)
            elif (display := _target_names.get(definition._get_address())) is None:
                display = _target_names[definition._get_address()] = call_str(io.GetTargetName)
            part("name.target")
        # GetHumanReadableName: a fallback after the definition's name - called only when there's none (up to 11 ms seen)
        definition_name = def_name(definition)
        human = call_str(io.GetHumanReadableName) if not display and not definition_name else ""
        part("name.human")
        record = {
            "i": addr(io),
            **named(display, definition_name, human, str(io.Class.Name)),
            "d": str(definition.Name) if definition is not None else "",
            "dp": try_(lambda: str(definition._path_name()), "") if definition is not None else "",  # (its panel's Details: in full)
            "c": io.Class.Name,
            "x": round(loc.X),
            "y": round(loc.Y),
            "z": round(loc.Z),
        }
        part("name.path")
        # a map exit with no text of its own: the area it leads to (the page: "Exit to <area>")
        if exit_area:
            record["exit"] = exit_area
        # what it is for a system only some games have (an air dome: "dome", its state re-read - _check_domes)
        if definition is not None:
            record.update(try_(lambda: games.GAME.objects.extra_fields(io, definition), {}) or {})
        # health (barrels, generators... - "h" / "m", the pawns' names: the page's health lines and bars as theirs), and
        # whether it explodes (its behaviours: a Behavior_Explode - its element from the explosion's damage type)
        if (health := Collector._health(io)) is not None:
            record["h"], record["m"] = health
            if not record.get("plant") and Collector._killed(io, record):
                record["kd"] = 1  # (killed already: an exploded barrel's wreck)
        # an elemental plant (the game's allegiance for them: inspector.plant_info) - the explosives' layer, but it
        # recharges: not killed at 0 health (_check_health)
        if definition is not None and (plant := try_(lambda: plant_info(definition), {})):
            record.update(plant)
        elif definition is not None and (explosion := try_(lambda: explosion_info(definition), {})):
            record.update(explosion)
        part("kind")
        # a level challenge object (a Vault symbol: its definition's Behavior_DiscoverLevelChallengeObject) - "lc", and
        # "found": 1 this player discovered it, 0 not yet, none not known (games.GAME.objects.discovered; re-read:
        # _check_discovered)
        if definition is not None and games.CHALLENGES in games.GAME.features and try_(lambda: discoverable(definition), False):
            record["lc"] = 1
            if (found := try_(lambda: games.GAME.objects.discovered(io, get_pc()))) is not None:
                record["found"] = int(found)
            part("challenge")
        # a buff you use (the Pre-Sequel's Moxxtails, BL2's shrines: inspector.buff_info) - not a container, whatever loot
        # list its balance has (the Moxxtails': EpicChestRedLoot, never handed out). The other objects activating a skill
        # (a switch console, the Space Hurps, BL2's whiskey barrel, the raid bosses' ooze / orb...) spawn nothing and have
        # no loot; BL2's Ammo shrine neither (no list: left as it was). (Not its price: bought ones, and golden chests
        # too (golden keys), cost something - bCostsToUse / CostsToUseAmount, 0 before they're unlocked.)
        # costs something to use (its primary use: bCostsToUse[0], CostsToUseAmount[0] - the slot machines' 85 credits,
        # probe_moxxtail.txt): the page's machines you pay (not a container: golden chests cost golden keys)
        if try_(lambda: io.bCostsToUse[0], 0) and (cost := try_(lambda: int(io.CostsToUseAmount[0]), 0)) > 0:
            record["cost"] = cost
        lootable = Collector._lootable(io, balance)
        if definition is not None and try_(lambda: buff_info(definition, lootable), False):
            record["buff"] = 1
            part("buff")
        elif lootable:
            part("buff")
            record["lootable"] = 1
            if try_(lambda: io.bCanBeUsed[0], 0):
                record["usable"] = 1  # for the usability hook: usable, then not = opened
            pools, slots, lists = loot_info(io, balance)
            part("loot")
            # each configuration's chance, its pools (their entries: the lootpools payload) - its type's if known, an
            # object's own at once; else worked out a few ms per tick (the collector's odds queue: _queue_odds)
            if lootodds.own_loot(io, balance):
                odds = try_(lambda: lootodds.container_odds(io, balance))
            else:
                odds = lootodds.cached_odds(balance)
            if odds:
                record["odds"] = odds
            part("odds")
            if pools:
                record["loot"] = pools
            if lists:
                record["lists"] = lists  # the page: an "Epic..." list = a chest
            if slots:
                record["slots"] = slots  # the page sizes containers by it
            if Collector._is_looted(io, client):
                record["looted"] = 1
        return record

    def _pawn_info(self, pawn: Any, me: Any) -> dict[str, Any]:
        addr = pawn._get_address()
        if (info := self._info.get(addr)) is not None:
            return info
        if me is not None and addr == me._get_address():
            kind = "me"
        elif self._is(pawn, "WillowPlayerPawn"):
            kind = "player"
        elif self._is(pawn, "WillowVehicle"):
            kind = "vehicle"
        elif me is not None and try_(lambda: pawn.IsEnemy(me), False):
            kind = "enemy"
        else:
            kind = "npc"
        if kind in ("me", "player"):
            name = named(try_(lambda: str(player_info(pawn).PlayerName), ""), "Player")
        elif kind == "vehicle":
            # Its own name (each game's: games.GAME.pawns.vehicle_name) - GetTargetName gives the driver's once someone
            # drives it
            name = named(try_(lambda: games.GAME.pawns.vehicle_name(pawn), "") or "",
                         def_name(try_(lambda: pawn.VehicleDef)), str(pawn.Class.Name))
        else:
            # Its balance's DisplayName (games.GAME.pawns.name - each game's: BL2's per playthrough): what GetTargetName
            # / GetMapDisplayName / GetTransformedName give - read as a property: calling those crashed the game (a
            # native fatal error from call_str here, helios_crash.log, 2026-09-23, Tundra Express)
            name = named(try_(lambda: games.GAME.pawns.name(pawn), "") or "", try_(lambda: games.GAME.pawns.raw_name(pawn), "") or "",
                         str(pawn.Class.Name))
            self._note_giver(addr, pawn, try_(lambda: list(pawn.MissionDirectives.MissionDirectives), []))  # (its missions)
        info = {"i": f"{addr:x}", "k": kind, **name}
        # a boss: its AI class says so (AIClassDefinition.bBoss - both games: few - the Pre-Sequel's 7 of 266), or the game
        # has had it as the boss of a boss bar this level (GRI.BossPawn: Deadlift - _note_boss)
        if kind not in ("me", "player", "vehicle") and ((self.level_id, addr) in self._boss_pawns
                                                         or try_(lambda: bool(pawn.AIClass.bBoss), False)):
            info["boss"] = 1
        if level := exp_level(pawn):  # re-read at each scan (enemies can level up)
            info["l"] = level
        self._info[addr] = info
        return info

    def _note_boss(self, wi: Any) -> None:
        """The boss bar's pawn (WillowGameReplicationInfo.BossPawn while bHasBossBar - replicated: a co-op client's too):
        a boss for the rest of the level - AIClassDefinition.bBoss marks only a few (not Deadlift, the Pre-Sequel's).
        Its cached description flagged at once (the pawninfo payload sends it)."""
        gri = try_(lambda: wi.GRI)
        if gri is None or not try_(lambda: bool(field(gri, "bHasBossBar")), False):
            return
        boss = try_(lambda: field(gri, "BossPawn"))
        if boss is None:
            return
        key = try_(lambda: boss._get_address(), 0)
        if key and (self.level_id, key) not in self._boss_pawns:
            self._boss_pawns.add((self.level_id, key))
            if (info := self._info.get(key)) is not None:
                info["boss"] = 1

    def _is_gear(self, inv: Any) -> bool:
        """inspector.is_gear, per item class (cached by its address)."""
        key = inv.Class._get_address()
        if (gear := self._gear_classes.get(key)) is None:
            gear = self._gear_classes[key] = bool(try_(lambda: is_gear(inv), False))
        return gear

    def _pickup_info(self, p: Any) -> dict[str, Any]:
        """A pickup's description (its name, kind, rarity...), kept - but one built before its item arrived (a co-op
        client: the pickup replicated first, its Inventory None or its item's name not there yet - it showed "Pickup ?"
        for good, the client seeing cash) built again every PICKUP_RETRY_EVERY until it has its name."""
        addr = p._get_address()
        if (info := self._info.get(addr)) is not None and (addr not in self._pickup_retry or time.monotonic() < self._pickup_retry[addr]):
            return info  # (the clock read only for one waiting for its item)
        inv = try_(lambda: p.Inventory)
        name = item_name(inv)
        if inv is None or not name:
            self._pickup_retry[addr] = time.monotonic() + PICKUP_RETRY_EVERY
        else:
            self._pickup_retry.pop(addr, None)
        info = {
            "i": f"{addr:x}",
            **named(name, def_name(inv.Class) if inv is not None else "", str(p.Class.Name)),
            "c": inv.Class.Name if inv is not None else "",
            "q": try_(lambda: int(p.InventoryRarityLevel), 0),
        }
        if inv is not None and (level := exp_level(inv)):
            info["l"] = try_(lambda: games.GAME.items.card_level(inv, level), level)  # (the card's: each game's)
        kind = games.GAME.items.pickup_kind(inv)
        # its own icon (the game's: its definition's PickupFlagIcon - fx_shared_items...Credits, Ammo_SMG...: the
        # tooltip / panel, served by /texture/<path>.png) - any usable item's, of a known kind or not ("other")
        if kind or (inv is not None and inv.Class.Name == "WillowUsableItem"):
            if (icon := try_(lambda: inv.DefinitionData.ItemDefinition.PickupFlagIcon)) is not None:
                if path := try_(lambda: str(icon._path_name()), ""):
                    info["fi"] = path
        if kind:  # ammo / cash / eridium / health / oxygen / mission (the page's pickup layers)
            info["pk"] = kind
            # how much it gives (the tooltip: "$ 22", "18 rounds") - worked out from its definition (amounts.py)
            if kind in ("cash", "eridium", "ammo"):
                if amount := try_(lambda: pickup_amount(inv, current_playthrough() + 1)):
                    info["am"] = amount
        if (mission := pickup_mission(inv)) is not None:
            info["ms"] = mission
        # a pickup you pay for, sitting on an interactive object (a Moxxtail's drink, once they're on sale: bCostsToPickUp,
        # 10 moonstones - its Base the Moxxtail, which lists it in Attached: probe_moxxtail_link.txt): "on" that
        # object (the page shows the object, with this price: [amount, its CostsToPickUpType's name])
        if try_(lambda: bool(p.bCostsToPickUp), False) and (base := try_(lambda: p.Base)) is not None \
                and try_(lambda: self._is(base, "WillowInteractiveObject"), False):
            info["on"] = f"{base._get_address():x}"  # (its id, as the object's record's "i": `addr` here is the pickup's)
            info["cost"] = [try_(lambda: int(p.CostsToPickUpAmount), 0),
                            str(getattr(try_(lambda: p.CostsToPickUpType), "name", "") or "")]
        self._info[addr] = info
        return info

    def _publish_state(self, now: float) -> None:
        pc = get_pc(possibly_loading=True)
        wi = ENGINE.GetCurrentWorldInfo()
        if pc is None or wi is None:
            return
        me = try_(lambda: games.GAME.pawns.local(pc))  # (each game's)
        view_yaw = try_(lambda: pc.Rotation.Yaw, 0)
        self._state_n += 1
        t0 = time.perf_counter()
        world_now = try_(lambda: float(wi.TimeSeconds), 0.0)
        self._skills.update(pc, world_now, now)
        self._check_scene(pc, wi, now)
        all_cinematic = try_(lambda: bool(field(wi.GRI, "bAllInCinematicMode")), False)  # every player in a cutscene
        self._note_boss(wi)
        t_skills = time.perf_counter()
        for _ in range(min(INFO_REFRESH_PER_TICK, len(self._stale_info))):
            self._info.pop(self._stale_info.pop(), None)  # (rebuilt when next read; gone ones: just dropped)
        players = []  # player pawns seen this update (the skill reader forgets the others)
        pawns = []
        infos: list[dict[str, Any]] = []  # id, kind, name, level, max health / shield: sent apart, on change
        health = {}
        # the slow report's breakdown: descriptions built (new pawns - every one after a scan's reset), the players'
        # part, vitals read through function calls
        info_s = players_s = 0.0
        info_n = vitals_n = 0
        me_addr = try_(lambda: me._get_address()) if me is not None else None
        pawn = wi.PawnList
        for n in range(MAX_PAWNS):
            if pawn is None:
                break
            t_pawn = time.perf_counter()
            try:
                # Vehicle seats (a turret's gunner seat...) are pawns of their own, at the vehicle: the
                # vehicle and its passengers are already shown
                # (reader(): the per-update reads through properties looked up once - ~10x cheaper)
                get = reader(pawn)
                # Hidden (bHidden): not in the game's world - an NPC parked hidden for a later scene (a bus stop Claptrap:
                # probe_bl1_npc.txt); as the pickups' and objects' - but a player: hidden while
                # respawning, shown where they'll come back (_respawn_state)
                hidden = get("bHidden") and self._pawn_info(pawn, me)["k"] not in ("me", "player")
                # new ones: NEW_PAWN_INFOS_PER_TICK described per tick, the others shown from the next ticks (ours first)
                later = (info_n >= NEW_PAWN_INFOS_PER_TICK and (pawn_key := pawn._get_address()) not in self._info
                         and pawn_key != me_addr)
                if not later and not get("bDeleteMe") and not get("bIsDead") and not hidden and not self._is_seat(pawn):
                    key = pawn._get_address()
                    new = key not in self._info  # (its description not cached yet: first seen, or since the last scan)
                    t_info = time.perf_counter()
                    info = self._pawn_info(pawn, me)
                    if new:
                        info_s += time.perf_counter() - t_info
                        info_n += 1
                    is_player = info["k"] in ("me", "player")
                    loc = get("Location")
                    # Driving, a player's properties go wrong (seen: max health = health): the functions
                    vehicle = try_(lambda: get("DrivenVehicle")) if is_player else None
                    driving = vehicle is not None
                    if driving and try_(lambda v=vehicle: self._is_seat(v), False):  # a turret / gunner seat: its vehicle (on the map)
                        vehicle = self._seat_vehicle(vehicle) or vehicle
                    if driving and not self._drive_logged:
                        self._drive_logged = True
                        self._check_driving(pawn)
                    # Health / shield: properties (cheap) every update - but the NPCs' (not fighting: 50 walking
                    # around Sanctuary) every HEALTH_EVERY, staggered, new ones at once
                    stagger = (n + self._state_n) % HEALTH_EVERY
                    if driving:
                        hp = None
                    elif info["k"] == "npc" and stagger and key in self._health:
                        hp = self._health[key]
                    else:
                        hp = self._vitals_vars(get)
                    if hp is None:  # no usable properties: function calls, staggered
                        hp = self._health.get(key)
                        if hp is None or not stagger:
                            hp = self._vitals(pawn)
                            vitals_n += 1
                    elif is_player and hp[3] and try_(lambda: get("Controller")) is not None:
                        # a player's shield from the functions: ShieldVar / ShieldMaxVar drop the fraction (57.70 read
                        # 57, the game showed 58 - its log's "vitals check"); ours, or everyone's on the host (a
                        # co-op client: the replicated properties only)
                        hp = (hp[0], hp[1], try_(pawn.GetShieldStrength, hp[2]) or 0.0, try_(pawn.GetMaxShieldStrength, hp[3]) or hp[3])
                    health[key] = hp
                    if new and len(self._vars_logged) < 3:  # (not per update: function calls, and a kind never met
                        self._check_vitals(pawn)             # - no vehicle around - kept it running for every pawn)
                    # A player respawning (dead, the New-U effect): the game parks the pawn somewhere,
                    # hidden - show where they'll come back instead (rs 1), or nothing if it doesn't say
                    # (rs 2: the position is meaningless)
                    if is_player:
                        players.append(pawn)
                    respawning, spot = self._respawn_state(pawn) if is_player else (False, None)
                    down = self._down_state(pawn) if is_player and not respawning else ""
                    skills = self._skills.player(pawn, now) if is_player else {}
                    if spot is not None:
                        loc = spot
                    # Its description ("pawninfo": sent on change) with its max health / shield (they rarely change)
                    hp_max, sh_max = _vital_max(hp[1]), _vital_max(hp[3])
                    oxygen = self._oxygen(pawn) if is_player and games.OXYGEN in games.GAME.features else None  # (the Oz meter)
                    infos.append({**info, **({"m": hp_max} if hp_max else {}), **({"sm": sh_max} if sh_max else {}),
                                  **({"om": _vital_max(oxygen[1])} if oxygen else {})})
                    extra = {
                        # the heading: the players' only (their arrows; the others are dots)
                        **({"r": view_yaw if info["k"] == "me" else get("Rotation").Yaw} if is_player else {}),
                        **({"s": _vital(hp[2])} if sh_max and hp[2] < hp[3] else {}),  # the shield: when not full
                        **({"ox": _vital(oxygen[0])} if oxygen and oxygen[0] < oxygen[1] else {}),  # oxygen: when not full
                        **({"vac": 1} if oxygen and self._in_vacuum(pawn) else {}),  # in a vacuum (else in air)
                        **({"rs": 1 if spot is not None else 2} if respawning else {}),
                        **({"dn": 1} if down == "crippled" else {"dd": 1} if down == "dead" else {}),
                        **({"mn": 1} if is_player and self._in_menu(pawn) else {}),
                        **({"ct": 1} if is_player and (all_cinematic or self._in_cutscene(pawn)) else {}),
                        # a vehicle's boost [left, max, seconds to full?] (its AfterburnerPool), when it has one
                        **({"bo": bo} if info["k"] == "vehicle" and (bo := self._boost(pawn, world_now)) else {}),
                        # driving: the vehicle's pawn id (a marker of its own, with its health)
                        **({"dv": dv} if driving and (dv := try_(lambda v=vehicle: f"{v._get_address():x}")) else {}),
                        **skills,
                    }
                    # What moves, compact (50 NPCs walking around Sanctuary: the stream's bulk): [id, x, y, z], then
                    # the health when not full, then the rest when there's any - data.js onState reads it back
                    row: list[Any] = [info["i"], round(loc.X), round(loc.Y), round(loc.Z)]
                    if hp_max and hp[0] < hp[1]:
                        row.append(_vital(hp[0]))
                    if extra:
                        row.append(extra)
                    pawns.append(row)
                    if is_player:
                        players_s += time.perf_counter() - t_pawn
            except Exception as ex:  # noqa: BLE001
                log_error("pawn", ex)
            pawn = try_(lambda p=pawn: field(p, "NextPawn"))
        t_pawns = time.perf_counter()
        self._health = health  # drops the pawns that are gone
        self._skills.forget({a for a in (try_(lambda p=p: field(p, "Controller")._get_address()) for p in players) if a})
        pickups = []
        items: dict[str, dict[str, Any]] = {}  # the gear pickups' items (their cards: "items"), by id
        budget = ITEMS_PER_UPDATE
        pickup_info_s = items_s = 0.0
        pickup_info_n = 0
        for key, ptr in list(self._pickups.items()):
            p = ptr()
            if p is None:
                del self._pickups[key]
                self._resting.pop(key, None)
                continue
            try:
                get = reader(p)  # (its class looked up once for the reads: see the pawns')
                if get("bDeleteMe") or get("bHidden"):
                    continue
                # at rest: its last record (gone - picked up: the reads above, each tick), read again now and then
                if (rest := self._resting.get(key)) is not None and now < rest[2]:
                    pickups.append(rest[0])
                    if rest[1] is not None:
                        items[rest[1]["i"]] = rest[1]
                    continue
                loc = get("Location")
                new_pickup = p._get_address() not in self._info
                t_info = time.perf_counter()
                pickup = {**self._pickup_info(p), "x": round(loc.X), "y": round(loc.Y), "z": round(loc.Z)}
                if new_pickup:
                    pickup_info_s += time.perf_counter() - t_info
                    pickup_info_n += 1
                # Gear: its item's record (its card: stats, parts - the page's panel when it's clicked; the backpack's
                # own, by the item's address: dropped / picked up, the same item) - built a few per update (function
                # calls: a boss's loot pile over a few updates); its type / element icons' keys on the map marker
                inv = try_(lambda get=get: get("Inventory"))
                item = None
                gear = inv is not None and self._is_gear(inv)
                if gear:
                    t_item = time.perf_counter()
                    item, built = try_(lambda inv=inv: ground_item(inv, budget > 0), (None, False))
                    items_s += time.perf_counter() - t_item
                    budget -= built
                    if item is not None:
                        items[item["i"]] = item
                        pickup["it"] = item["i"]
                        pickup.update({k: item[k] for k in ("wt", "el") if k in item})
                pickups.append(pickup)
                # at rest (and its card built, if it's gear): read again in PICKUP_RESTING_EVERY - staggered by its
                # address the first time (a level's pickups all at rest at once: not all re-read in one tick)
                complete = p._get_address() not in self._pickup_retry  # (described: not again in a moment)
                if (not gear or item is not None) and complete and try_(lambda get=get: games.GAME.objects.pickup_at_rest(get), False):
                    first = key not in self._resting
                    later = PICKUP_RESTING_EVERY * ((1 + (key >> 4) % 10 / 10) if first else 1)
                    self._resting[key] = (pickup, item, now + later)
                else:
                    self._resting.pop(key, None)
            except Exception as ex:  # noqa: BLE001
                log_error("pickup", ex)
        t_pickups = time.perf_counter()
        # Three record channels by how often they change (the stream grew fast with nothing moving - the user:
        # everything went out 10 times a second), each sending only what changed (Hub.publish_records): the pickups, the
        # pawns' descriptions, the state - what moves (only the pawns that did, with the time). Descriptions and pickups
        # first: a new pawn's arrives with (or before) its first move (the page waits for it anyway).
        self.hub.publish_records("items", "items", list(items.values()), {"level": self.level_id})  # (before their pickups)
        self.hub.publish_records("pickups", "pickups", pickups, {"level": self.level_id})
        self.hub.publish_records("pawninfo", "pawns", infos, {"level": self.level_id})
        paused = try_(lambda: games.GAME.world.paused(wi), False)  # the game paused (its menu: each game's)
        self.hub.publish_records("state", "pawns", pawns, {"level": self.level_id, "hz": self.rate, **({"paused": 1} if paused else {})},
                                 {"t": round(now, 3)})  # (the time: not a change)
        t_end = time.perf_counter()
        if (t_end - t0) * 1000 > SLOW_MS:  # slow: which part (and how many pawns / pickups)
            for part, a, b in (("skills", t0, t_skills), ("pawns", t_skills, t_pawns), ("pickups", t_pawns, t_pickups),
                               ("json", t_pickups, t_end)):
                if (ms := (b - a) * 1000) > 1.0:
                    self._timings.add("state." + part, ms)
            self._timings.size("pawns", len(pawns))
            self._timings.size("pickups", len(pickups))
            if DIAGNOSTICS:  # (the finer breakdown: debug only - paths.DIAGNOSTICS)
                for part, part_s in (("pawns.info", info_s), ("pawns.players", players_s), ("pickups.info", pickup_info_s),
                                     ("pickups.items", items_s)):
                    if part_s * 1000 > 1.0:
                        self._timings.add("state." + part, part_s * 1000)
                self._timings.size("new pawn infos", info_n)
                self._timings.size("new pickup infos", pickup_info_n)
                self._timings.size("vitals calls", vitals_n)

    @staticmethod
    def _down_state(pawn: Any) -> str:
        """"crippled" (down, fighting for their life), "dead" (died: ragdoll / death camera, before the
        respawn) or "". Seen in game (probe_respawn.txt): crippled = InjuredState
        INJURED_Targeted + InjuredDeadState INJUREDDEAD_None; dead = InjuredState still
        INJURED_Targeted, InjuredDeadState INJUREDDEAD_InitRagdoll; respawning / fine: INJURED_Not.
        Plain property reads."""
        injured = getattr(try_(lambda: field(pawn, "InjuredState")), "name", None)
        if injured is None or injured == "INJURED_Not":
            return ""
        dead = getattr(try_(lambda: field(pawn, "InjuredDeadState")), "name", None)
        return "dead" if dead not in (None, "INJUREDDEAD_None") else "crippled"

    @staticmethod
    def _in_menu(pawn: Any) -> bool:
        """Whether the player has a menu open. Seen in game (probe_menu.txt, co-op host, every
        player): PlayerReplicationInfo.bGFxMenuOpen 1 while any menu is open, the pawn's
        bViewingStatusMenu too while it's the status menu (inventory, map, skills). Both replicated,
        plain property reads."""
        if try_(lambda: bool(field(pawn, "bViewingStatusMenu")), False):
            return True
        pri = try_(lambda: field(pawn, "PlayerReplicationInfo"))
        return pri is not None and try_(lambda: bool(field(pri, "bGFxMenuOpen")), False)

    @staticmethod
    def _in_cutscene(pawn: Any) -> bool:
        """Whether the player is in a cutscene: their controller's cinematic mode (probe_cutscene_watch.txt:
        the level script's SeqAct_ToggleCinematicMode -> SetCinematicMode, bCinematicMode True, the HUD
        hidden, input ignored - a video's too). Controllers: everyone's on the host, only yours on a
        co-op client (the GRI's bAllInCinematicMode covers all of them). Property reads."""
        controller = try_(lambda: field(pawn, "Controller"))
        return controller is not None and try_(lambda: bool(field(controller, "bCinematicMode")), False)

    @staticmethod
    def _respawn_state(pawn: Any) -> tuple[bool, Any]:
        """(respawning, where they'll come back or None). Seen in game (probe_respawn.txt, during
        the respawn effect): the pawn hidden, parked somewhere (where: up to the game - never assumed),
        bAwaitingInjuredRespawn set, AwaitingRespawnResurrectLocation = the spot (at
        AwaitingRespawnTravelStation, a ResurrectTravelStation). Plain property reads."""
        if not try_(lambda: field(pawn, "bHidden"), False):
            return False, None
        if not any(try_(lambda f=f: bool(field(pawn, f)), False)
                   for f in ("bAwaitingInjuredRespawn", "bIsAwaitingRespawn", "bAwaitingRespawn")):
            return False, None
        spot = try_(lambda: field(pawn, "AwaitingRespawnResurrectLocation"))
        if spot is None or (spot.X == 0 and spot.Y == 0 and spot.Z == 0):
            return True, None
        return True, spot

    @staticmethod
    def _vitals_vars(get: Any) -> tuple[float, float, float, float] | None:
        """(health, max, shield, max shield) from the pawn's replicated properties (get: its reader()) - plain
        reads, much cheaper than the function calls. Verified on the player pawn (2026-09-23): HealthVar /
        HealthMaxVar exact, ShieldVar / ShieldMaxVar the shield rounded down. None if unusable."""
        hp_max = try_(lambda: float(get("HealthMaxVar")), 0.0)
        if not hp_max:
            return None
        sh_max = try_(lambda: float(get("ShieldMaxVar")), 0.0)
        return (
            try_(lambda: float(get("HealthVar")), 0.0),
            hp_max,
            try_(lambda: float(get("ShieldVar")), 0.0) if sh_max else 0.0,
            sh_max,
        )

    def _check_driving(self, pawn: Any) -> None:
        """Once: a driving player's health properties next to the functions, in the log (to verify
        which to trust while driving)."""
        log(f"vitals check (player driving) on {pawn.Name}: GetHealth={try_(pawn.GetHealth)}"
            f" GetMaxHealth={try_(pawn.GetMaxHealth)} HealthVar={try_(lambda: pawn.HealthVar)}"
            f" HealthMaxVar={try_(lambda: pawn.HealthMaxVar)}; vehicle {try_(lambda: pawn.DrivenVehicle.Name)}"
            f" GetHealth={try_(lambda: pawn.DrivenVehicle.GetHealth())} GetMaxHealth={try_(lambda: pawn.DrivenVehicle.GetMaxHealth())}")

    def _vitals(self, pawn: Any) -> tuple[float, float, float, float]:
        """(health, max health, shield, max shield) from the functions; the shield only asked for
        when it has one. The fallback for pawns whose properties read 0."""
        hp_max = try_(pawn.GetMaxHealth, 0) or 0
        hp = try_(pawn.GetHealth, 0) if hp_max else 0
        sh_max = try_(pawn.GetMaxShieldStrength, 0) if hasattr(pawn, "GetMaxShieldStrength") else 0
        sh = try_(pawn.GetShieldStrength, 0) if sh_max else 0
        return (hp, hp_max, sh or 0, sh_max or 0)

    def _check_vitals(self, pawn: Any) -> None:
        """Once per pawn kind: the properties next to the functions, in the log (to verify them)."""
        name = str(pawn.Class.Name)
        kind = "player" if "PlayerPawn" in name else "vehicle" if "Vehicle" in name else "ai"
        if kind in self._vars_logged:
            return
        hp, hp_max, sh, sh_max = self._vitals(pawn)
        if hp_max:
            self._vars_logged.add(kind)
            log(
                f"vitals check ({kind}) on {pawn.Name}: GetHealth={hp} GetMaxHealth={hp_max}"
                f" HealthVar={try_(lambda: pawn.HealthVar)} HealthMaxVar={try_(lambda: pawn.HealthMaxVar)};"
                f" GetShieldStrength={sh} GetMaxShieldStrength={sh_max}"
                f" ShieldVar={try_(lambda: pawn.ShieldVar)} ShieldMaxVar={try_(lambda: pawn.ShieldMaxVar)}"
                f" bHasShieldVar={try_(lambda: pawn.bHasShieldVar)}",
            )

    def _client_markers(self, tracker: Any, active_addr: int | None) -> list[dict[str, Any]]:
        """The objective markers on a co-op client, where the game registers no waypoint components
        (probe_client_markers.txt): from the level's WillowWaypoint actors, each carrying its
        WaypointInfo {LinkedObjective, ObjectiveSetRestrictions} (probe_client_waypoints.txt).
        One is shown - as the host's active components are - when its objective's mission is picked up,
        the objective isn't done, and it belongs to the mission's current step: one of its restrictions
        is a current objective set (ActiveObjectiveSet / SubObjectiveSets), or with none, the objective
        is in one. Property reads only. No quest givers (a client has nothing for them)."""
        entries = try_(lambda: tracker.MissionList)
        if entries is None:
            return []
        by_mission = {a: n for n, a in self._log.entry_addresses()}  # mission address -> MissionList index
        steps: dict[int, tuple[set[int], set[int], tuple[int, ...]] | None] = {}  # per mission, read once

        def current(mission: Any) -> tuple[set[int], set[int], tuple[int, ...]] | None:
            """(its current sets, their objectives, its progress) if picked up, else None."""
            key = mission._get_address()
            if key not in steps:
                steps[key] = None
                n = by_mission.get(key)
                entry = try_(lambda: entries[n]) if n is not None else None
                status = str(getattr(try_(lambda: entry.Status), "name", "")) if entry is not None else ""
                if status not in ("", "MS_NotStarted", "MS_Complete"):
                    sets = [s for s in [try_(lambda: entry.ActiveObjectiveSet)] + list(try_(lambda: list(entry.SubObjectiveSets), []) or [])
                            if s is not None]
                    objectives = {o._get_address() for s in sets for o in try_(lambda s=s: list(s.ObjectiveDefinitions), []) or []
                                  if o is not None}
                    progress = tuple(int(v) for v in try_(lambda: list(entry.ObjectivesProgress), []) or [])
                    steps[key] = ({s._get_address() for s in sets}, objectives, progress)
            return steps[key]

        markers = []
        for ptr in self._actors.get("waypoints", ()):
            w = ptr()
            if w is None:
                continue
            try:
                info = try_(lambda w=w: w.WaypointInfo)
                objective = try_(lambda: info.LinkedObjective)
                mission = try_(lambda o=objective: o.Outer) if objective is not None else None
                if mission is None or not hasattr(mission, "ObjectiveDefs") or (step := current(mission)) is None:
                    continue
                sets, objectives, progress = step
                restrictions = {s._get_address() for s in try_(lambda: list(info.ObjectiveSetRestrictions), []) or [] if s is not None}
                if not (restrictions & sets if restrictions else objective._get_address() in objectives):
                    continue
                i = _mission_index(mission).get(objective._get_address())
                if i is not None and i < len(progress) and progress[i] >= (try_(lambda o=objective: int(o.ObjectiveCount), 1) or 1):
                    continue  # done
                loc = w.Location
                markers.append({
                    "i": addr(w),
                    "k": "objective",
                    "x": round(loc.X),
                    "y": round(loc.Y),
                    "z": round(loc.Z),
                    "rad": try_(lambda w=w: int(w.AreaRadius), 0) or 0,
                    "tracked": mission._get_address() == active_addr,
                    "mission": named(try_(lambda m=mission: str(m.MissionName), ""), def_name(mission)),
                    "objective": named(try_(lambda o=objective: str(o.ProgressMessage), ""), def_name(objective)),
                })
            except Exception as ex:  # noqa: BLE001
                log_error("client mission marker", ex)
        return markers

    def _npc_givers(self, active_addr: int | None, skip: set[int]) -> list[dict[str, Any]]:
        """Quest-giver markers ("!") worked out from the NPCs' / objects' own lists of missions they give /
        take back (_note_giver: NPCs, the bounty board) against the mission log - a mission it gives
        that can be picked up now, or one it takes back that's ready to hand in (MissionLog
        .giver_states). A co-op client has no directive waypoints at all, and the host's miss givers
        too (Sanctuary, 2026-09-24: Marcus offering Rock, Paper, Genocide, only the tracked objective
        registered). The same markers as the game's ("directive"), one per NPC / object: its first such
        mission ("mission" / "mi") and every one ("list": {i, n, end: 1 for one to hand in} - an NPC or
        the bounty board can have several); skip: the ones (addresses) that already have one from the
        game. Property reads only."""
        markers = []
        states = self._log.giver_states() if self._givers else {}
        logged = self._log.ids() if self._givers else set()
        pc = get_pc() if self._givers else None
        for key, (ptr, directives) in list(self._givers.items()):
            giver = ptr()  # an NPC, or an object (the bounty board)
            if giver is None:
                del self._givers[key]
                continue
            if key in skip:
                continue
            try:
                listed, tracked = [], False
                for mission, begins, ends in directives:
                    mid = mission_id(mission)
                    state = states.get(mid, "")
                    if state != "end":  # can be picked up now: each game's word (games.GAME.missions.offered)
                        offered = try_(lambda m=mission, s=state, i=mid: games.GAME.missions.offered(pc, m, s, i in logged), False)
                        state = "begin" if begins and offered else ""
                    if ((state == "begin" and begins) or (state == "end" and ends)) and all(e["i"] != mid for e in listed):
                        entry = {"i": mid, **named(try_(lambda m=mission: str(m.MissionName), ""), def_name(mission))}
                        if state == "end":
                            entry["end"] = 1
                        listed.append(entry)
                        tracked = tracked or mission._get_address() == active_addr
                if listed:
                    loc, first = giver.Location, listed[0]
                    markers.append({
                        "i": f"g{key:x}", "k": "directive", "x": round(loc.X), "y": round(loc.Y), "z": round(loc.Z),
                        "rad": 0, "tracked": tracked, "mission": {k: v for k, v in first.items() if k not in ("i", "end")},
                        "mi": first["i"], "by": f"{key:x}", "list": listed,
                    })
            except Exception as ex:  # noqa: BLE001
                log_error("quest giver", ex)
        return markers

    def _publish_missions(self) -> None:
        """Quest markers the game shows: every mission waypoint component that is bActive.

        Verified in game (probe_missions.py): MissionTracker.MissionWaypoints[] = {Mission,
        Waypoints[]}, the waypoints being MissionObjectiveWaypointComponent (an objective: WaypointInfo.
        LinkedObjective) or MissionDirectiveWaypointComponent (a quest giver / turn-in, on an NPC);
        only the displayed ones are bActive. The marker sits on the component's Owner: a
        WillowWaypoint whose AreaRadius > 0 is an area ("somewhere in this circle"), 0 a point.
        """
        tracker = self._tracker() if self._tracker is not None else None
        if not self._missions_readable():
            return
        started = mark = time.perf_counter()
        parts: dict[str, float] = {}  # (the slow-task report's breakdown - diagnostics)

        def part(name: str) -> None:
            nonlocal mark
            now = time.perf_counter()
            parts[name] = now - mark
            mark = now

        # The mission log's fast pass first (the tracked / active missions' objectives): the markers and the givers'
        # "!" / "?" below then use this second's statuses, not the last one's (a mission turned in: its "?" lingered)
        if not self._log.fast(tracker):
            self._next_log = 0.0  # the list changed (a mission started...): a full pass next tick
        part("fast")
        self._publish_log()
        part("log")
        active = try_(lambda: games.GAME.missions.active(tracker))
        active_addr = active._get_address() if active is not None else None
        markers, giver_npcs = [], set()
        states = None  # the log's missions to pick up / hand in (giver_states): read once, for the game's directives
        # the game's own markers (from the level's actors), else the tracker's waypoint components
        by_actors = (game_markers := games.GAME.missions.markers(self._actors, tracker, active_addr)) is not None
        if by_actors:
            markers = game_markers
            marker_parts = games.GAME.missions.marker_parts
            if DIAGNOSTICS and sum(marker_parts.values()) * 1000 > SLOW_MS:  # slow: which part - debug only
                for name, part_s in marker_parts.items():
                    if part_s * 1000 > 1.0:
                        self._timings.add("missions.markers." + name, part_s * 1000)
                self._timings.size("waypoints", len(self._actors.get("waypoints", ())))
        for entry in [] if by_actors else try_(lambda: list(tracker.MissionWaypoints), []):
            mission = try_(lambda e=entry: e.Mission)
            for comp in try_(lambda e=entry: list(e.Waypoints), []):
                try:
                    if comp is None or not comp.bActive or (owner := comp.Owner) is None:
                        continue
                    loc = owner.Location
                    objective = try_(lambda c=comp: c.WaypointInfo.LinkedObjective)
                    kind = "directive" if "Directive" in str(comp.Class.Name) else "objective"
                    if kind == "directive":
                        giver_npcs.add(owner._get_address())  # ("by": the page links the NPC / object)
                    marker = {
                        "i": addr(comp),
                        "k": kind,
                        "x": round(loc.X),
                        "y": round(loc.Y),
                        "z": round(loc.Z),
                        "rad": try_(lambda o=owner: int(owner.AreaRadius), 0) or 0,
                        "tracked": mission is not None and mission._get_address() == active_addr,
                        "mission": named(try_(lambda m=mission: str(m.MissionName), ""), def_name(mission)),
                    }
                    if mission is not None:
                        marker["mi"] = mission_id(mission)  # (the page links its mission in the log)
                    if kind == "directive":
                        marker["by"] = addr(owner)
                        # its mission ready to hand in: the page's turn-in "?" (the game's directive has no such flag)
                        if states is None:
                            states = try_(lambda: self._log.giver_states(), {}) or {}
                        if mission is not None and states.get(mission_id(mission)) == "end":
                            marker["end"] = 1
                    if objective is not None:
                        marker["objective"] = named(try_(lambda o=objective: str(o.ProgressMessage), ""), def_name(objective))
                    elif (exit_text := games.GAME.objects.exit_text(owner)):
                        marker["objective"] = named(exit_text, "")  # (a map exit the objective is past: "Exit to ...")
                    markers.append(marker)
                except Exception as ex:  # noqa: BLE001
                    log_error("mission marker", ex)
        if not markers and self._actors.get("waypoints") and not by_actors:  # a co-op client: none registered here
            markers = self._client_markers(tracker, active_addr)
        part("markers")
        markers += self._npc_givers(active_addr, giver_npcs)
        part("givers")
        payload = {
            "level": self.level_id,
            "tracked": named(try_(lambda: str(active.MissionName), ""), def_name(active)) if active is not None else None,
            "markers": markers,
        }
        missions_json = json.dumps(payload, separators=(",", ":"))
        if missions_json != self._missions_json:
            self._missions_json = missions_json
            self.hub.publish("missions", missions_json)
        part("json")
        if DIAGNOSTICS and (time.perf_counter() - started) * 1000 > SLOW_MS:  # slow: which part - debug only
            for name, part_s in parts.items():
                if part_s * 1000 > 1.0:
                    self._timings.add("missions." + name, part_s * 1000)

    def _missions_readable(self) -> bool:
        """Whether the missions can be read now (games.GAME.missions.readable - each game's: where its log comes from)."""
        tracker = self._tracker() if self._tracker is not None else None
        return bool(try_(lambda: games.GAME.missions.readable(tracker), False))

    def _full_log(self) -> None:
        """One step of the full pass; published when the cycle completes."""
        tracker = self._tracker() if self._tracker is not None else None
        started = time.perf_counter()
        if self._missions_readable() and self._log.step(tracker, self._player_controllers):
            # the "via" table: the player's unlocked stations checked (one array), rebuilt when they changed
            if try_(lambda: self._travel.update(get_pc(possibly_loading=True), level_name), False):
                self._log.via = self._travel.via
                self._log.dirty = True
            self._publish_log()
            self._update_area_level()
        if DIAGNOSTICS and (time.perf_counter() - started) * 1000 > SLOW_MS:  # slow: which part - debug only
            parts = dict(self._log.step_parts)
            self._timings.size("mission log entries per step", int(parts.pop("n", 0)))
            for name, part_s in parts.items():
                if part_s * 1000 > 1.0:
                    self._timings.add("mission log." + name, part_s * 1000)

    def _update_area_level(self) -> None:
        """The level of the area the player is in, as the game has it: the game stage of the regions
        this map's missions use (probe_region.txt: Tundra Express -> Tundra, stage 13; enemies
        12-15; a region not visited yet: -1, left out) - "lv": [lowest, highest] in the level payload,
        republished when it changes. A few function calls, after each full mission pass."""
        level = self._level
        pc = get_pc(possibly_loading=True)
        if not level or not level.get("map") or pc is None:
            return
        stages = sorted({s for r in self._log.map_regions(level["map"])
                         if (s := try_(lambda r=r: int(pc.GetGameStageFromRegion(r)), 0)) > 0})
        lv = [stages[0], stages[-1]] if stages else None
        if lv != level.get("lv"):
            self._set_level({**{k: v for k, v in level.items() if k != "lv"}, **({"lv": lv} if lv else {})}, keep_lv=False)

    @staticmethod
    def _player_controllers() -> list[Any]:
        """The local controller, then every other player's the game has here (the host has them all;
        a co-op client only its own)."""
        pcs, seen = [], set()
        local = get_pc(possibly_loading=True)
        wi = ENGINE.GetCurrentWorldInfo()
        pawn = try_(lambda: wi.PawnList)
        candidates = [local]
        for _ in range(MAX_PAWNS):
            if pawn is None:
                break
            if "PlayerPawn" in str(pawn.Class.Name):
                candidates.append(try_(lambda p=pawn: p.Controller))
            pawn = try_(lambda p=pawn: p.NextPawn)
        for pc in candidates:
            if pc is not None and hasattr(pc, "PlayerReplicationInfo") and pc._get_address() not in seen:
                seen.add(pc._get_address())
                pcs.append(pc)
        return pcs

    def _publish_log(self) -> None:
        """The mission log, only when something in it changed (definitions are cached: a change is
        a status / progress / current step / tracked mission)."""
        if self._log.defs_dirty:  # the definitions: static, only when the list changes (large: texts - the new ones go out)
            self.hub.publish_records("missiondefs", "missions", self._log.defs_payload()["missions"])
        if self._log.dirty:  # the live part: small
            live = self._log.payload(self.level_id)
            self.hub.publish_records("missionlog", "missions", live.pop("missions"), live)

    def _publish_players(self) -> None:
        wi = ENGINE.GetCurrentWorldInfo()
        pc = get_pc(possibly_loading=True)
        if wi is None or pc is None:
            return
        started = time.perf_counter()
        players = read_players(wi, try_(lambda: games.GAME.pawns.local(pc)), pc)
        if DIAGNOSTICS and (time.perf_counter() - started) * 1000 > SLOW_MS:  # slow: which part - debug only
            for name, part_s in players_parts.items():
                if part_s * 1000 > 1.0:
                    self._timings.add("players." + name, part_s * 1000)
        self._players_pending = not players_complete()
        if self._players_pending:  # gear cards left to build (a budget per pass): again soon - the next pass's cards
            self._next_players = time.monotonic() + PLAYERS_RETRY
            if self._players_shown:  # (not half a player again: the complete one when its cards are built)
                return
        self._players_shown = True  # (the first pass of a level / page: published as it is - the pane's top at once)
        self.hub.publish_records("players", "players", players, {"level": self.level_id})  # (only the fields that changed go out)

    # endregion
