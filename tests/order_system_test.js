/* ------------------------------------------------------------------------------------------
 * tests/order_system_test.js — does the order system (Worker + D1) refuse wrong orders and never
 * sell the same stock twice?
 *
 *   wrangler d1 execute gt-orders --local --file worker/schema.sql
 *   wrangler d1 execute gt-orders --local --file worker/seed.sql      (fresh stock: run before each test)
 *   wrangler dev --local --var ALLOWED_ORIGINS:http://localhost:8000
 *   node tests/order_system_test.js http://localhost:8787 http://localhost:8000
 *
 * It places test orders, so it runs only against a local copy, never the live Worker.
 * Uses the workbook's small stock lines: D003/P013 has 5, D002/P008 has 3, D006/P018 has 7.
 * ------------------------------------------------------------------------------------------ */
'use strict';
const [url, origin] = process.argv.slice(2);
if (!url || !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(url)) {
  console.log('usage: node tests/order_system_test.js http://localhost:8787 <allowed origin>   (local copy only)');
  process.exit(2);
}
const data = require('../data/data.json');
const price = (sku) => (data.products.find((p) => p.SKU_ID === sku) || { Distributor_Billing_Price_INR: 100 }).Distributor_Billing_Price_INR;
const run = Date.now().toString(36).toUpperCase().slice(-6);
let n = 0;
function order(rid, dist, lines, change) {
  const id = run + String(++n).padStart(3, '0');
  const ls = lines.map(([sku, qty]) => ({ sku, qty, price: price(sku) }));
  return Object.assign({ order_id: `ORD-${rid}-${id}`, idempotency_key: `CALL-${rid}-${id}:v1`, retailer_id: rid, distributor_id: dist,
    lines: ls, total_inr: ls.reduce((s, l) => s + l.qty * l.price, 0) }, change || {});
}
const post = (o) => fetch(url + '/orders', { method: 'POST', headers: { 'content-type': 'application/json', Origin: origin || '' }, body: JSON.stringify(o) })
  .then(async (r) => Object.assign({ status: r.status }, await r.json()));

let passed = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { passed++; console.log('  ok   ' + name); }
  else { failures.push(name); console.log('  FAIL ' + name + (detail ? '\n       ' + JSON.stringify(detail) : '')); }
}

(async () => {
  console.log('Wrong orders are refused, nothing stored');
  const wrongPrice = order('R042', 'D005', [['P001', 2]]); wrongPrice.lines[0].price = 100; wrongPrice.total_inr = 200;
  let r = await post(wrongPrice);
  check('price below the billing price', r.status === 400 && /billing price/.test(r.error), r);
  r = await post(order('R042', 'D001', [['P001', 2]]));
  check("another distributor than the shop's", r.status === 400 && /distributor/.test(r.error), r);
  r = await post(order('R042', 'D005', [['X01', 2]]));
  check('a product code in the wrong form', r.status === 400 && r.error === 'bad order', r);
  r = await post(order('R042', 'D005', [['P099', 1]]));
  check('a product that does not exist', r.status === 400 && /unknown product/.test(r.error), r);
  r = await post(order('R999', 'D005', [['P001', 1]]));
  check('a shop that does not exist', r.status === 400 && /unknown shop/.test(r.error), r);
  r = await post(order('R021', 'D003', [['P013', 6]]));
  check('more than the stock (6 of 5)', r.status === 409 && /not enough/.test(r.error), r);

  console.log('A good order is stored once');
  const good = order('R042', 'D005', [['P001', 1]]);
  const first = await post(good), again = await post(good);
  check('valid order -> receipt', first.ok && !first.duplicate && /^DMS-D005-/.test(first.dms_ref), first);
  check('sent again -> the same receipt, no second order', again.ok && again.duplicate && again.dms_ref === first.dms_ref, again);

  console.log('Two calls never take the same stock');
  const race = await Promise.all([post(order('R021', 'D003', [['P013', 5]])), post(order('R022', 'D003', [['P013', 5]]))]);
  check('two orders for the last 5 at the same moment -> exactly one accepted', race.filter((x) => x.ok).length === 1 && race.filter((x) => x.status === 409).length === 1, race);
  r = await post(order('R023', 'D003', [['P013', 1]]));
  check('...then nothing is left: the next order is refused', r.status === 409, r);
  const many = await Promise.all(Array.from({ length: 10 }, (_, i) => post(order(['R011', 'R012', 'R013'][i % 3], 'D002', [['P008', 1]]))));
  check('ten orders of 1 at once for 3 in stock -> exactly 3 accepted', many.filter((x) => x.ok).length === 3, many.map((x) => x.status));
  const same = order('R051', 'D006', [['P018', 4]]);
  const twenty = await Promise.all(Array.from({ length: 20 }, () => post(same)));
  check('one order (4 of 7) sent 20 times at once -> one receipt for all', twenty.every((x) => x.ok) && new Set(twenty.map((x) => x.dms_ref)).size === 1, twenty.map((x) => x.status));
  r = await post(order('R052', 'D006', [['P018', 3]]));
  check('...its stock was taken once: the other 3 can still be ordered', r.ok && !r.duplicate, r);
  r = await post(order('R053', 'D006', [['P018', 1]]));
  check('...and then none are left', r.status === 409, r);

  console.log(`\n${passed} passed, ${failures.length} failed`);
  if (failures.length) process.exit(1);
})().catch((e) => { console.log('could not reach the order system: ' + e.message); process.exit(1); });
