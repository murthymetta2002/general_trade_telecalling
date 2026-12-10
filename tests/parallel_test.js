/* ------------------------------------------------------------------------------------------
 * tests/parallel_test.js — do calls running at the same time get in each other's way?
 *
 *   node tests/parallel_test.js
 *
 * In production one server runs many calls at once. Here every shop that may be called (97) is
 * called twice: first one call after another, then all 97 calls open together, taking one turn
 * of each call in turn (round-robin). Each call must book exactly what it booked when it ran
 * alone, every order must get its own idempotency key, and the shared data (stock, prices)
 * must be unchanged afterwards: a call only reads it.
 * ------------------------------------------------------------------------------------------ */
'use strict';
const path = require('path');
const R = (f) => path.join(__dirname, '..', f);
const Catalog = require(R('engine/catalog.js'));
const Planner = require(R('engine/planner.js'));
const Conversation = require(R('engine/dialogue.js'));
const common = require(R('lang/common.js'));
const packs = {};
['en', 'hi', 'ta', 'te', 'kn', 'ml', 'mr', 'gu', 'bn', 'or', 'as'].forEach((c) => { packs[c] = require(R('lang/' + c + '.js')); });
const data = require(R('data/data.json'));
const cat = new Catalog(data);
const planner = new Planner(cat);
const before = JSON.stringify([data.inventory, data.products]);

const ids = data.retailers.filter((r) => r.Do_Not_Call_Flag !== 'Yes').map((r) => r.Retailer_ID);

// The shopkeeper's answer depends only on the question asked: yes to the opening offer,
// no to reminders and cross-sell, "that's all" when asked for more, yes to the read-back.
function answer(c, turn) {
  const p = c.pending && c.pending.type;
  if (turn === 0) return 'haan';
  if (p === 'crossSell' || p === 'remind') return 'nahi';
  if (p === 'anythingElse' || p === 'order') return 'bas itna hi';
  return 'haan';
}
const open = (id) => { const c = new Conversation({ catalog: cat, planner, retailerId: id, common, packs }); c.start(); return c; };
const booked = (c) => {
  const s = c.summary();
  return JSON.stringify({ outcome: s.outcome, lines: s.order && s.order.lines.map((l) => l.sku + 'x' + l.qty), total: s.order && s.order.total_inr });
};

// 1. One call after another.
const alone = {};
for (const id of ids) {
  const c = open(id);
  for (let t = 0; t < 12 && !c.ended; t++) c.respond(answer(c, t));
  alone[id] = booked(c);
}

// 2. All calls open at once, turns interleaved.
const calls = ids.map((id) => ({ id, c: open(id), turn: 0 }));
for (let round = 0; round < 12; round++) {
  for (const x of calls) if (!x.c.ended) { x.c.respond(answer(x.c, x.turn)); x.turn++; }
}

const placed = calls.filter((x) => x.c.summary().outcome === 'order_placed');
const keys = new Set(placed.map((x) => x.c.summary().order.idempotency_key));
const mixed = calls.filter((x) => booked(x.c) !== alone[x.id]).map((x) => x.id);
const checks = [
  [`${calls.length} calls open at the same time all placed an order`, placed.length === calls.length],
  ['each call booked exactly what it booked when run alone' + (mixed.length ? ' (different: ' + mixed.join(', ') + ')' : ''), mixed.length === 0],
  [`every order has its own idempotency key (${keys.size} of ${placed.length})`, keys.size === placed.length],
  ['stock and prices are unchanged: calls only read the shared data', JSON.stringify([data.inventory, data.products]) === before],
];
checks.forEach(([name, ok]) => console.log((ok ? '  ok   ' : '  FAIL ') + name));
const failed = checks.filter(([, ok]) => !ok).length;
console.log(failed ? `${failed} check(s) failed` : 'calls running at the same time do not affect each other');
process.exit(failed ? 1 : 0);
