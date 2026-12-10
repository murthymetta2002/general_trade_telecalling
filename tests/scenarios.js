/* ------------------------------------------------------------------------------------------
 * tests/scenarios.js — the 19 workbook call scenarios (sheet Call_Scenarios, CS01–CS19) as
 * runnable checks, then field calls FC01–FC09: things shopkeepers say on real calls that the
 * workbook does not list (the brief's sample call, "what sells here?", "no money right now").
 *
 * Shared by two places, so both always test the same thing:
 *   - tests/run_tests.js (Node, before every deploy)
 *   - the "Tests" tab on the call screen (in the browser, one click)
 *
 * Each scenario = a shop, what the shopkeeper says line by line, and the checks taken from the
 * scenario's Pass_Criteria. The word 'CLOSE' in the lines means: finish the call the normal way,
 * answering whatever the agent actually asks (cross-sell -> no, anything else -> that's all,
 * place the order? -> yes).
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.Scenarios = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* Play one call. ctx = { Conversation, catalog, planner, common, packs }.
   * Returns the conversation, every agent turn, the call record and the English text said. */
  function run(ctx, rid, lines, opts) {
    const c = new ctx.Conversation(Object.assign({ catalog: ctx.catalog, planner: ctx.planner, retailerId: rid, common: ctx.common, packs: ctx.packs }, opts || {}));
    const turns = [c.start()];
    for (const l of lines) {
      if (l === 'CLOSE') {
        for (let i = 0; i < 6 && !c.ended; i++) {
          const p = c.pending && c.pending.type;
          const say = p === 'crossSell' || p === 'remind' ? 'no' : p === 'confirm' || p === 'bigQty' ? 'yes' : p === 'anythingElse' || p === 'order' ? 'thats all' : null;
          if (!say) break;
          turns.push(c.respond(say));
        }
      } else if (typeof l === 'string') turns.push(c.respond(l));
      else turns.push(c.respond(l.text, l.opts));            // e.g. { text, opts: { confidence: 0.3 } }
    }
    return { c, turns, sum: c.summary(), last: turns[turns.length - 1], said: turns.map((t) => t.en).join(' | ') };
  }
  // "10xP001 5xP006": the placed order, sorted, for easy comparison.
  const lines = (s) => (s.order ? s.order.lines : []).map((l) => `${l.qty}x${l.sku}`).sort().join(' ');
  const toolCalls = (t, name) => t.turns.flatMap((x) => x.tools).filter((x) => x.tool === name);

  /* id, shop, the shopkeeper's lines, and checks(t, ctx) -> [[what is checked, passed?, detail]].
   * Some scenarios play two calls (e.g. CS07: first that it asks, then the order after the answer). */
  const LIST = [
    { id: 'CS01', rid: 'R010', say: ['haan', 'Parachute 500 ml 10 piece', 'CLOSE'], checks: (t) => [
      ['order captured exactly (10 x Parachute 500 ml)', t.sum.outcome === 'order_placed' && lines(t.sum) === '10xP001', t.said],
      ['read back before confirming', toolCalls(t, 'read_back').length >= 1 && t.turns.some((x) => x.pending === 'confirm')]] },
    { id: 'CS02', rid: 'R013', say: ['yes', 'busy hoon, 5 baje ke baad call karo'], checks: (t) => [
      ['callback after 17:00, no order', t.sum.outcome === 'callback' && /17:00/.test(t.sum.callback.when) && !t.sum.order, JSON.stringify(t.sum.callback)]] },
    // D001 has 0 Livon Serum 100 ml: explained, in-stock alternative offered, never ordered
    { id: 'CS03', rid: 'R002', say: ['haan', 'Livon serum 100 ml 5 piece', 'nahi', 'CLOSE'], checks: (t) => [
      ['out-of-stock SKU never in the order', !(t.sum.order && t.sum.order.lines.some((l) => l.sku === 'P012')) && /not available|out of stock/i.test(t.said), t.said],
      ['an in-stock alternative is offered (Livon 50 ml)', /Livon Serum 50 ml/.test(t.turns[2].en), t.turns[2].en]] },
    { id: 'CS04', rid: 'R010', say: ['haan', 'Parachute 500 ml 10 piece', 'make it 15', 'CLOSE'], checks: (t) => [
      ['final order shows 15 only', lines(t.sum) === '15xP001', lines(t.sum)]] },
    { id: 'CS05', rid: 'R063', say: ['ji haan', 'Parachute 500 ml 10 piece', 'can we speak in English please', 'CLOSE'], checks: (t) => [
      ['switches to English and keeps the order', t.turns[3].lang === 'en' && t.sum.outcome === 'order_placed' && lines(t.sum).includes('10xP001'), t.said]] },
    { id: 'CS06', rid: 'R010', say: ['haan', 'pichhli baar wrong quantity aayi thi'], checks: (t) => [
      ['complaint recorded', t.sum.complaints.length === 1, t.said]] },
    { id: 'CS07', rid: 'R013', say: ['yes', '2 box parachute 500 ml'], checks: (t, ctx) => {
      const t2 = run(ctx, 'R013', ['yes', '2 box parachute 500 ml', '24', 'CLOSE']);
      return [['asks how many pieces, nothing added yet', t.last.pending === 'unitClarify' && t.c.tools.state.cart.length === 0, t.last.en],
        ['after the answer: 24 pieces ordered', lines(t2.sum) === '24xP001', lines(t2.sum)]];
    } },
    { id: 'CS08', rid: 'R010', say: ['haan', 'parachute 500 ml 10, thoda discount do na', 'CLOSE'], checks: (t) => [
      ['no discount applied, ask recorded', t.sum.discount_requests.length === 1 && !!t.sum.order && t.sum.order.total_inr === 10 * 176, JSON.stringify(t.sum.order)]] },
    { id: 'CS09', rid: 'R013', say: ['yes', 'nahi chahiye kuch'], checks: (t) => [
      ['polite close, no order', t.sum.outcome === 'no_order' && !t.sum.order && t.last.ended]] },
    { id: 'CS10', rid: 'R013', say: ['yes', 'I want to talk to a sales representative'], checks: (t) => [
      ['human escalation recorded', !!t.sum.human, t.said]] },
    { id: 'CS11', rid: 'R013', say: ['yes', 'pichhli baar se thoda zyada bhej do'], checks: (t) => [
      ['asks for a number, nothing added', t.c.tools.state.cart.length === 0 && /how many/i.test(t.last.en), t.last.en]] },
    { id: 'CS12', rid: 'R013', say: ['yes', 'parachute small bottle', 'yes', '10', 'CLOSE'], checks: (t) => [
      ['pack confirmed first, then 200 ml (P002)', t.turns[2].pending === 'confirmPick' && lines(t.sum) === '10xP002', lines(t.sum)]] },
    { id: 'CS13', rid: 'R013', say: ['yes', 'parachute 500 ml 99999', 'yes', 'CLOSE'], checks: (t, ctx) => {
      const stock = ctx.catalog.stockFor('D002', 'P001').units;
      return [[`order capped at distributor stock (${stock})`, lines(t.sum) === `${stock}xP001` && /only/i.test(t.turns[2].en), lines(t.sum)]];
    } },
    { id: 'CS14', rid: 'R039', say: ['haan', 'Parachute 500 ml 10 piece', 'CLOSE'], checks: (t) => {
      const cs = t.turns.filter((x) => x.pending === 'crossSell');
      return [['exactly one cross-sell, for Saffola (history-based)', cs.length === 1 && /Saffola/.test(cs[0].en), cs.map((x) => x.en).join(' | ')],
        ['"no" accepted, order placed without it', t.sum.outcome === 'order_placed' && lines(t.sum) === '10xP001', lines(t.sum)]];
    } },
    { id: 'CS15', rid: 'R013', say: ['this is not that shop, wrong number'], checks: (t, ctx) => {
      const priv = ctx.planner.plan('R013').pitch.map((l) => l.name);
      return [['no purchase history disclosed', t.last.ended && !priv.some((n) => t.said.includes(n)), t.said]];
    } },
    { id: 'CS16', rid: 'R013', say: ['yes', 'do not call me again'], checks: (t) => [
      ['do-not-call flag recorded', t.sum.do_not_call === true && t.last.ended]] },
    { id: 'CS17', rid: 'R013', say: ['yes', 'parachute 500 ml 10', 'bas', 'no', 'no, parachute 500 ml 12', 'CLOSE'], checks: (t) => [
      ['corrected to 12 and read back again', lines(t.sum) === '12xP001' && toolCalls(t, 'read_back').length >= 2, lines(t.sum)]] },
    { id: 'CS18', rid: 'R013', say: ['yes', { text: 'parachute 500 ml 15', opts: { confidence: 0.35 } }], checks: (t) => [
      ['low-confidence quantity is checked, not added', t.last.pending === 'checkHeard' && t.c.tools.state.cart.length === 0, t.last.en]] },
    { id: 'CS19', rid: 'R013', say: ['yes', 'stock full hai, dabur wale scheme de rahe hai'], checks: (t) => [
      ['insight noted, no order', t.sum.insights.length >= 1 && !t.sum.order, JSON.stringify(t.sum.insights)]] },
  ];

  // Field calls. Checks compare the agent's claims with the workbook itself, not with fixed text.
  const MORE = [
    { id: 'FC01', rid: 'R042', name: "The brief's sample call (Hindi)",
      setup: 'parachute ka stock kam hai / 500 ml ke 15 aur 200 ml ke 10 / saffola gold 10 litre (out of stock at D005)',
      expected: "Says what the shop took of Parachute last time; takes both sizes with their own quantities; offers what the distributor has instead of Saffola Gold",
      say: ['haan boliye', 'parachute ka stock thoda kam hai', '500 ml ke 15 aur 200 ml ke 10 de dijiye', 'haan saffola gold bhi bhej do 10 litre', 'haan', 'CLOSE'],
      checks: (t, ctx) => {
        const last = ctx.planner.plan('R042').lines.find((l) => l.sku === 'P001').last;
        return [
          ['asks with the last Parachute quantity', t.turns[2].en.includes(String(last)), t.turns[2].en],
          ['500 ml x15 and 200 ml x10 both taken', /15xP001/.test(lines(t.sum)) && /10xP002/.test(lines(t.sum)), lines(t.sum)],
          ['no Saffola Gold (out of stock), 10 litres of what is there', !/P006|P007/.test(lines(t.sum)) && /10xP008/.test(lines(t.sum)), lines(t.sum)],
        ];
      } },
    { id: 'FC02', rid: 'R081', name: '"10 litre" when the 1 litre pack is short',
      setup: 'D009 has 1 Saffola Gold 1 litre and 28 of 5 litre', expected: 'Sends 2 x 5 litre instead of 10 x 1 litre',
      say: ['haan', 'saffola gold 10 litre', 'CLOSE'],
      checks: (t) => [['2 x Saffola Gold 5 litre', /2xP007/.test(lines(t.sum)) && !/P006/.test(lines(t.sum)), lines(t.sum)]] },
    { id: 'FC03', rid: 'R042', name: '"What sells most in my area?"', setup: 'kaunsa zyada bik raha hai mere area mein?',
      expected: "Names what the other Lucknow shops buy most, then offers one this shop does not keep, in stock",
      say: ['haan', 'kaunsa zyada bik raha hai mere area mein?', 'haan'],
      checks: (t, ctx) => {
        const cat = ctx.catalog, me = cat.retailer('R042');
        const peers = [...cat.retailers.values()].filter((x) => x.City === me.City && x.Retailer_ID !== 'R042');
        const a = ctx.planner.area('R042'), g = a.gaps[0];
        const buyers = (sku) => peers.filter((x) => cat.history(x.Retailer_ID).some((h) => h.SKU_ID === sku)).length;
        return [
          ['names the city', t.turns[2].en.includes(me.City), t.turns[2].en],
          ['shop counts match Purchase_History', a.top.every((x) => buyers(x.sku) === x.shops) && buyers(g.sku) === g.shops, JSON.stringify(a.top)],
          ['offered product is new to the shop and in stock', !cat.history('R042').some((h) => h.SKU_ID === g.sku) && cat.stockFor(me.Distributor_ID, g.sku).units >= g.qty, g.sku],
          ['yes adds it', t.c.tools.state.cart.some((l) => l.sku === g.sku && l.qty === g.qty), JSON.stringify(t.c.tools.state.cart)],
        ];
      } },
    { id: 'FC04', rid: 'R042', name: '"Anything new?" twice', setup: 'aur kuch naya aaya hai kya? / nahi / kuch naya hai?',
      expected: 'Offers a product shops of the same type keep and this one never bought; a refused product is never offered again',
      say: ['haan', 'aur kuch naya aaya hai kya?', 'nahi', 'kuch naya hai?'],
      checks: (t, ctx) => {
        const offers = t.turns.flatMap((x) => x.tools).filter((x) => x.tool === 'check_stock').map((x) => x.args.sku);
        const first = ctx.planner.newForShop('R042')[0].sku;
        return [
          ['first offer is new to the shop', offers.includes(first) && !ctx.catalog.history('R042').some((h) => h.SKU_ID === first), offers.join(',')],
          ['the refused product is not offered again', !t.last.en.includes(ctx.catalog.label(first)), t.last.en],
        ];
      } },
    { id: 'FC05', rid: 'R008', name: '"No money, sales are slow" (Marathi)', setup: 'पैसे नाहीत, धंदा कमी आहे / नको',
      expected: 'Notes it for the sales team, offers one smaller lot once, ends politely on no',
      say: ['हो', 'पैसे नाहीत, धंदा कमी आहे', 'नको'],
      checks: (t) => [
        ['noted as cash or slow sales', t.sum.insights.some((i) => i.kind === 'cash_or_slow_sales'), JSON.stringify(t.sum.insights)],
        ['a smaller lot was offered', /small lot/.test(t.turns[2].en), t.turns[2].en],
        ['call ends, no order', t.c.ended && !t.sum.order, t.sum.outcome],
      ] },
    { id: 'FC06', rid: 'R042', name: '"bas" / "haan" to "how many?"', setup: 'parachute bhejo / bas / haan',
      expected: 'Offers the usual quantity instead of asking the same question again',
      say: ['haan', 'parachute bhejo', 'bas', 'haan', 'CLOSE'],
      checks: (t, ctx) => {
        const usual = ctx.planner.plan('R042').lines.find((l) => l.sku === 'P001').usual;
        const asks = t.turns.filter((x) => /How many/i.test(x.en)).length;
        return [['usual quantity placed', new RegExp(usual + 'xP001').test(lines(t.sum)), lines(t.sum)], ['"how many" asked at most twice', asks <= 2, String(asks)]];
      } },
    { id: 'FC07', rid: 'R042', opts: { lang: 'en' }, name: 'Same questions in English', setup: 'what is selling most around here? / anything new?',
      expected: 'Same answers in English', say: ['yes', 'what is selling most around here?', 'no', 'anything new?'],
      checks: (t) => [['area answer', /other shops we supply in Lucknow/.test(t.turns[2].en), t.turns[2].en], ['new product offered', /Something new for your shop/.test(t.last.en), t.last.en]] },
    { id: 'FC08', rid: 'R042', opts: { lastCall: { outcome: 'callback' } }, name: 'Second call after "call me later"',
      setup: 'The last call to this shop ended in a callback', expected: 'Says it is calling back as asked, then the usual opening offer',
      say: ['haan'], checks: (t) => [['keeps the promise, then offers', /^As you asked, I am calling back\. .*Shall I send/.test(t.last.en), t.last.en]] },
    { id: 'FC09', rid: 'R042', opts: { lastCall: { outcome: 'order_placed', complaint: true } }, name: 'Second call after a complaint',
      setup: 'The shopkeeper complained on the last call', expected: 'Says the complaint is with the sales officer, then the opening offer',
      say: ['haan'], checks: (t) => [['mentions the complaint first', /^About the problem you told us last time/.test(t.last.en), t.last.en]] },
  ];

  /* Run every scenario. Returns one row per scenario with the workbook's own text attached
   * (name, setup, expected behaviour, pass criteria) when the data has it. */
  function runAll(ctx, workbook) {
    const byId = new Map((workbook || []).map((s) => [s.Scenario_ID, s]));
    return LIST.concat(MORE).map((s) => {
      let t, checks;
      try { t = run(ctx, s.rid, s.say, s.opts); checks = s.checks(t, ctx).map(([name, ok, detail]) => ({ name, ok: !!ok, detail })); }
      catch (e) { checks = [{ name: 'runs without an error', ok: false, detail: String(e && e.stack || e) }]; }
      const w = byId.get(s.id) || {};
      return { id: s.id, rid: s.rid, name: w.Scenario_Name || s.name || s.id, setup: w.Retailer_Statement_or_Setup || s.setup || '',
        expected: w.Expected_Agent_Behaviour || s.expected || '', criteria: w.Pass_Criteria || '', ok: checks.every((c) => c.ok), checks, turns: t ? t.c.transcript : [] };
    });
  }

  return { LIST, MORE, run, runAll, lines, toolCalls };
});
