/* ------------------------------------------------------------------------------------------
 * tests/stress_test.js — hundreds of random calls, checking the safety rules after EVERY turn.
 *
 *   node tests/stress_test.js [calls]      (default 400 calls; same random sequence every run)
 *
 * The shopkeeper's lines are picked at random from a mixed pool (orders, changes, yes/no, noise,
 * off-topic, other languages), so the agent meets odd orders of events no script would try.
 * After each turn these must hold, whatever was said:
 *   - the agent did not crash and said something
 *   - no order line is above distributor stock, every quantity is a whole number >= 1
 *   - the order total equals quantity x billing price (no invented prices)
 *   - a confirmed order matches exactly the version the shopkeeper last heard read back
 *   - after an order is placed, it never changes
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
const cat = new Catalog(require(R('data/data.json')));
const planner = new Planner(cat);

// Seeded random numbers, so a failure can be repeated exactly.
let seed = 20261210;
const rand = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
const pick = (a) => a[Math.floor(rand() * a.length)];

const POOL = [
  'haan', 'yes', 'no', 'nahi', 'bas', "that's all", 'haan confirm karo', 'jo bola wahi bhej do', 'same as last time',
  'kya lena chahiye mujhe?', 'pichli baar kya liya tha?', 'aur kya hai aapke paas?', 'saffola gold 5 litre 300 bhej do',
  'last week 2 bottle toot ke aaye the', 'saffola ka price kya hai?', 'margin kitna milega?', 'make parachute 15',
  'send 10 Parachute 100ml and 2 dozen Livon', 'parachute bada wala 3', 'aap bataiye kya bhejna chahiye',
  'Parachute 500 ml 10 piece', 'parachute 500 ml 99999', 'saffola gold 1 litre 5', 'livon 3', 'set wet gel 20',
  'make it 15', '20', '0', '-4', '2 box parachute', 'parachute small bottle', 'the big one', '500 wala', 'dozen',
  'nihar remove karo', 'cancel the order', 'kitne ka hai', 'stock hai kya', 'total kitna hua', 'delivery kab',
  'discount do', 'rate kam karoge toh 20 warna 10', 'dabur scheme de raha hai', 'pichli baar maal kam aaya',
  'busy hoon, 5 baje call karo', 'call me tomorrow', 'manager se baat karao', 'do not call again', 'wrong number',
  'owner nahi hai', 'thoda zyada bhej do', 'what is the weather', 'who are you', 'repeat please', 'hello?',
  'Hindi mein bolo', 'speak in English', 'தமிழில் பேசுங்க', 'ಹೌದು', 'হ্যাঁ', 'ना', 'पैराशूट 500 एमएल दस पीस', '', '???', '12345678',
];

const calls = parseInt(process.argv[2] || '400', 10);
const ids = [...cat.retailers.keys()];
let turns = 0, problems = [];

for (let n = 0; n < calls && problems.length < 10; n++) {
  const rid = pick(ids);
  const c = new Conversation({ catalog: cat, planner, retailerId: rid, common, packs });
  const said = [];
  let placed = null;
  try {
    c.start();
    for (let i = 0; i < 14 && !c.ended; i++) {
      const line = i === 0 ? pick(['haan', 'yes', 'ji']) : pick(POOL);
      said.push(line);
      const t = c.respond(line, rand() < 0.1 ? { confidence: rand() } : undefined);
      turns++;
      const T = c.tools, st = T.state, fail = (why) => problems.push(`${rid} after [${said.join(' / ')}]: ${why}`);
      if (!t.text || !t.text.trim()) fail('agent said nothing');
      for (const l of st.cart) {
        const stock = cat.stockFor(T.dist, l.sku).units;
        if (!Number.isInteger(l.qty) || l.qty < 1) fail(`bad quantity ${l.qty} for ${l.sku}`);
        if (l.qty > stock) fail(`${l.sku} qty ${l.qty} above stock ${stock}`);
      }
      const sum = T.lines().reduce((a, l) => a + l.qty * cat.product(l.sku).Distributor_Billing_Price_INR, 0);
      if (T.total() !== sum) fail(`total ${T.total()} != ${sum}`);
      if (st.order) {
        // The order carries the version it was made from (idempotency key "call:v7"): when it first
        // appears, that must be the version the shopkeeper last heard read back.
        const v = +st.order.idempotency_key.split(':v')[1];
        if (!placed && v !== st.readBackVersion) fail(`order v${v} confirmed but last read-back was v${st.readBackVersion}`);
        const now = JSON.stringify(st.order.lines);
        if (placed && placed !== now) fail('order changed after it was placed');
        placed = now;
      }
    }
  } catch (e) {
    problems.push(`${rid} after [${said.join(' / ')}]: CRASH ${e.stack.split('\n').slice(0, 2).join(' ')}`);
  }
}

console.log(`${calls} random calls, ${turns} turns checked`);
if (problems.length) { console.log('PROBLEMS:\n  ' + problems.join('\n  ')); process.exit(1); }
console.log('all safety rules held on every turn');
