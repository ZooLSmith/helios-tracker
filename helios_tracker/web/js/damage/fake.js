// A test aid (the user: multi-player views tested alone): localStorage "helios.dev.fakePlayers" = N (1-7) - N fake
// players, made as fake packets: the mod's messages changed as they come in (data.js, before any handler), so every
// part of the page takes them its normal way - the players' list (a copy of the page's own player, gear and all), the
// map (a pawn beside them, following them), the damage log (an actor each, handed the page's own player's hits in
// turn: theirs, then each fake's - the enemies' totals stay true, only who dealt them changes). Read once, when the
// page loads; nothing changed when unset. In the browser's console:
//   localStorage.setItem("helios.dev.fakePlayers", "2"); location.reload()   - off: localStorage.removeItem(...)

const KEY = "helios.dev.fakePlayers";
const FIRST_ID = 4000000000; // a fake's damage log id (far from the mod's; a Uint32 column's)
const HEAL = 128; // (damage/store.js FLAG.HEAL)
const SPREAD = 400; // how far from the page's player their pawns stand (game units, around them)

const count = (() => {
  try { return Math.max(0, Math.min(7, Math.floor(Number(globalThis.localStorage?.getItem(KEY)) || 0))); } catch { return 0; }
})();
// (its pawn's id a string, as the mod's - hex addresses: the page reads them back from its HTML, data-id)
const fakes = Array.from({ length: count }, (_, i) => ({ id: FIRST_ID + i, pawn: `fake${i + 1}`, n: `Fake ${i + 1}` }));
let mePawn = null, meActor = null, turn = 0;

/** A message as it came (data.js: a record channel's whole, an event's message) -> as the page should take it. */
export function fakePackets(name, msg) {
  if (!count || !msg) return msg;
  switch (name) {
    case "pawninfo": {
      const me = msg.pawns.find((p) => p.k === "me");
      mePawn = me ? me.i : mePawn;
      return me ? { ...msg, pawns: [...msg.pawns, ...fakes.map((f) => ({ ...me, i: f.pawn, k: "player", n: f.n }))] } : msg;
    }
    case "state": {
      const row = msg.pawns.find((r) => r[0] === mePawn);
      if (!row) return msg;
      const [, x, y, z, ...more] = row;
      return { ...msg, pawns: [...msg.pawns, ...fakes.map((f, i) => {
        const a = (2 * Math.PI * i) / count;
        return [f.pawn, x + SPREAD * Math.cos(a), y + SPREAD * Math.sin(a), z, ...more];
      })] };
    }
    case "players": {
      const me = msg.players.find((p) => p.local);
      return me ? { ...msg, players: [...msg.players, ...fakes.map((f) => ({ ...me, i: f.pawn, n: f.n, local: false, host: false }))] } : msg;
    }
    case "damage": return msg.b ? { ...msg, b: msg.b.map(batch) } : msg;
    case "damage-history": return msg.b || msg.defs ? { ...msg, defs: defs(msg.defs), b: (msg.b || []).map(batch) } : msg;
    default: return msg;
  }
}

/** Definitions with the fakes' actors (the page's own player's, under their names, linked to their pawns). */
function defs(d) {
  const actors = d?.a || {};
  for (const [id, def] of Object.entries(actors)) if (def.k === "me") meActor = Number(id);
  return { ...d, a: { ...actors, ...Object.fromEntries(fakes.map((f, i) => [f.id, { k: "player", n: f.n, o: 1000 + i, m: f.pawn }])) } };
}

/** A damage batch: the fakes defined, the page's own player's hits handed out in turn. */
function batch(b) {
  const out = { ...b, ...defs(b) };
  if (b.h) {
    out.h = b.h.map((row) => {
      if (row[1] !== meActor || row[1] === row[2] || row[5] & HEAL) return row;
      const who = turn++ % (count + 1);
      return who ? [row[0], fakes[who - 1].id, ...row.slice(2)] : row;
    });
  }
  return out;
}
