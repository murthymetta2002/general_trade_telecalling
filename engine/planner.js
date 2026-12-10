/* ------------------------------------------------------------------------------------------
 * engine/planner.js — the thinking done BEFORE the phone rings
 *
 * For each retailer it decides:
 *   WHO   to call first   -> call list sorted by a score (skips do-not-call shops)
 *   WHAT  to offer        -> products that are "due" (time since last order is near the usual gap)
 *   HOW MUCH              -> the retailer's usual quantity, never more than distributor stock
 *   ONE cross-sell        -> only if the shop's own history supports it and stock exists
 *
 * It is plain arithmetic on the workbook (no AI), so every suggestion can be explained:
 * the "why" text on each line is shown in the pre-call panel on screen.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.Planner = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // A product is "due" once 80% of the shop's usual buying gap has passed.
  // Example: buys every 20 days, last bought 17 days ago -> 17/20 = 0.85 -> due.
  // 80% (not 100%) so we call a little before they run out, not after.
  const DUE_AT = 0.8;
  // Keep the opening short, the way a salesperson talks: two products from the last order.
  // The rest of the due products come up later ("anything you are missing?" reminders).
  const PITCH_LINES = 2;

  // Round to a whole number of pieces, at least 1.
  function round(x) { return Math.max(1, Math.round(x)); }

  class Planner {
    constructor(catalog) { this.cat = catalog; }

    /* Full plan for one retailer: every product they buy with its numbers, what to pitch,
     * what is blocked by stock, the cross-sell, and a priority score for the call list. */
    plan(retailerId) {
      const cat = this.cat;
      const r = cat.retailer(retailerId);
      if (!r) throw new Error('Unknown retailer ' + retailerId);
      const dist = r.Distributor_ID;
      const freq = r.Purchase_Frequency_Days;
      const bought = new Set(cat.history(retailerId).map((h) => h.SKU_ID));

      const lines = cat.history(retailerId).map((h) => {
        const p = cat.product(h.SKU_ID);
        const stock = cat.stockFor(dist, h.SKU_ID);
        const dueRatio = h.Days_Since_Last_Order / freq;
        // Usual order size = 2 parts average monthly + 1 part last order.
        // The average is steady; the last order shows the latest trend. (In this data the last order
        // is ~0.86 of the monthly average, so the average is close to one order's size.)
        const usual = round((h.Average_Monthly_Quantity_Units * 2 + h.Last_Order_Quantity_Units) / 3);
        const suggested = Math.min(usual, stock.units);              // never suggest more than the distributor has
        // The opening offer repeats the LAST order ("same as last time?"), which is what a shopkeeper
        // remembers. Only offered when the distributor can supply all of it.
        const repeatQty = h.Last_Order_Quantity_Units;
        // If out of stock, find in-stock alternatives to offer instead.
        const subs = stock.units > 0 ? [] : cat.substitutes(dist, h.SKU_ID, 2);
        return {
          sku: h.SKU_ID, name: cat.label(h.SKU_ID), brand: p.Brand, price: p.Distributor_Billing_Price_INR,
          last: h.Last_Order_Quantity_Units, previous: h.Previous_Order_Quantity_Units, avgMonthly: h.Average_Monthly_Quantity_Units,
          daysSince: h.Days_Since_Last_Order, dueRatio: +dueRatio.toFixed(2), due: dueRatio >= DUE_AT,
          usual, suggested, repeatQty, stock: stock.units, stockStatus: stock.status, substitutes: subs,
          mrp: p.MRP_INR, margin: p.MRP_INR - p.Distributor_Billing_Price_INR,   // shopkeeper's earning per piece
          why: `${h.Days_Since_Last_Order} days since last order vs ${freq}-day cycle; usual ${usual} (avg ${h.Average_Monthly_Quantity_Units}, last ${h.Last_Order_Quantity_Units})` +
            (stock.units < usual ? `; distributor has ${stock.units}` : ''),
        };
      }).sort((a, b) => b.dueRatio - a.dueRatio || b.usual * b.price - a.usual * a.price);

      // Sorted most overdue first. Pitch = due AND in stock. Blocked = due but out of stock.
      const pitch = lines.filter((l) => l.due && l.stock >= l.repeatQty).slice(0, PITCH_LINES);
      // Other due products the shop usually buys: the agent reminds about these before closing
      // ("last time you also took X, shall I add it?"). Low-stock ones are offered at what is available.
      const remind = lines.filter((l) => l.due && l.stock > 0 && !pitch.includes(l))
        .map((l) => Object.assign({}, l, { repeatQty: Math.min(l.repeatQty, l.stock) }));
      // What they bought most recently (for "what did I buy last time?"): newest first.
      const recent = lines.slice().sort((a, b) => a.daysSince - b.daysSince || b.last * b.price - a.last * a.price);
      const blocked = lines.filter((l) => l.due && l.stock === 0);
      const crossSell = this.crossSell(r, bought, pitch);

      // Priority score 0-100 for the call list (0 for do-not-call), four parts that each score 0-100:
      //   urgency   45%  how far the most overdue product is past its buying cycle (4 cycles = full marks;
      //                  in this data half the shops are 2.6 cycles late, so a lower cap would rate them all 100)
      //   value     30%  likely order (opening offer + reminders) against the shop's typical order (3x = full)
      //   stock     15%  share of due products the distributor can actually supply today
      //   cross-sell 10% one suggestion the shop's own history supports, in stock
      const maxDue = lines.length ? Math.max(...lines.map((l) => l.dueRatio)) : 0;
      const pitchValue = pitch.concat(remind).reduce((s, l) => s + l.repeatQty * l.price, 0);
      const dueLines = lines.filter((l) => l.due);
      const parts = [
        { key: 'urgency', label: 'Urgency (days since order ÷ cycle)', weight: 45, value: Math.round(Math.min(maxDue / 4, 1) * 100) },
        { key: 'value', label: 'Likely order value ÷ typical order', weight: 30, value: Math.round(Math.min(pitchValue / (3 * (r.Typical_Order_Value_INR || 1)), 1) * 100) },
        { key: 'stock', label: 'Due products in stock at distributor', weight: 15, value: dueLines.length ? Math.round(100 * dueLines.filter((l) => l.stock > 0).length / dueLines.length) : 0 },
        { key: 'cross', label: 'Cross-sell the history supports', weight: 10, value: crossSell ? 100 : 0 },
      ];
      const score = r.Do_Not_Call_Flag === 'Yes' ? 0 : Math.round(parts.reduce((s, x) => s + x.weight * x.value, 0) / 100);
      // How urgent, in words, for the call list: past the cycle / due (80% of it) / not yet.
      const status = maxDue >= 1 ? 'overdue' : maxDue >= DUE_AT ? 'due' : 'not due';

      return {
        retailer: r, distributor: dist, lines, pitch, remind, recent, blocked, crossSell,
        pitchValue, maxDue: +maxDue.toFixed(2), score, scoreParts: parts, status,
        skip: r.Do_Not_Call_Flag === 'Yes' ? 'Do-not-call flag in Retailer_Master' : null,
        reasons: [
          `Buys every ${freq} days; most overdue line is at ${Math.round(maxDue * 100)}% of the cycle`,
          pitch.length ? `Opening offer (repeat of last order): ${pitch.map((l) => l.repeatQty + ' x ' + l.name).join(', ')}` : 'Nothing due yet',
          remind.length ? `Remind before closing: ${remind.map((l) => l.name).join(', ')}` : null,
          blocked.length ? `Out of stock at ${dist}: ${blocked.map((l) => l.name).join(', ')}` : null,
          crossSell ? `Cross-sell: ${crossSell.name}. ${crossSell.why}` : 'No cross-sell that the history supports',
        ].filter(Boolean),
      };
    }

    /* Picks ONE cross-sell product (or none).
     * Order of preference:
     *   1. the workbook's Cross_Sell_Opportunity label, but only when the purchase history agrees (fromLabel)
     *      (our data check found many labels that do not fit, e.g. "Saffola Oats" for shops that already buy oats)
     *   2. simple rules from the history itself (buys 200 ml -> offer 500 ml, buys Parachute -> offer Saffola, ...)
     * A product is skipped if the shop already buys it, it is already in the pitch, or the distributor has none.
     * Quantity is small on purpose (a first trial): 3 pieces, or 12 oats sachets. */
    crossSell(r, bought, pitch) {
      const cat = this.cat;
      const brands = new Set([...bought].map((s) => cat.product(s).Brand));
      const has = (...skus) => skus.some((s) => bought.has(s));
      const inPitch = new Set(pitch.map((l) => l.sku));
      const ok = (sku) => !bought.has(sku) && !inPitch.has(sku) && cat.stockFor(r.Distributor_ID, sku).units > 0;
      const label = r.Cross_Sell_Opportunity || '';
      const options = [];

      if (label.startsWith('Parachute 200 ml to 500 ml') && has('P002') && !has('P001'))
        options.push(['P001', 'Buys Parachute 200 ml often; the 500 ml gives a better margin per ml', true]);
      if (label.startsWith('Saffola Oats') && !has('P009', 'P010', 'P011'))
        options.push(['P011', 'Workbook flags oats and the shop has never bought them; 40 g sachets are a low-risk trial', true]);
      if (label.startsWith('Livon / Set Wet') && !brands.has('Livon') && !brands.has('Set Wet'))
        options.push(['P013', 'Workbook flags personal care and the shop has no Livon or Set Wet yet; 50 ml is a small first stock', true]);
      // Rules from the history itself (used when the label does not fit or is "No clear opportunity").
      if (has('P002') && !has('P001')) options.push(['P001', 'Regular buyer of Parachute 200 ml; 500 ml is the natural trade-up']);
      if (brands.has('Parachute') && !has('P006', 'P007', 'P008')) options.push(['P006', 'Buys Parachute but no Saffola cooking oil yet']);
      if (has('P006', 'P007', 'P008') && !has('P009', 'P010', 'P011')) options.push(['P011', 'Buys Saffola oil; oats sachets go to the same health-conscious shoppers']);
      if ((brands.has('Parachute') || brands.has('Nihar')) && !brands.has('Livon')) options.push(['P013', 'Hair-oil buyers also stock a serum; Livon 50 ml is a small first stock']);

      for (const [sku, why, fromLabel] of options) {
        if (ok(sku)) {
          const p = cat.product(sku);
          // Proof from the data: how many shops of the same type already buy it ("40% of mini-marts like yours").
          const peers = [...cat.retailers.values()].filter((x) => x.Outlet_Type === r.Outlet_Type && x.Retailer_ID !== r.Retailer_ID);
          const peerShare = peers.length ? Math.round(100 * peers.filter((x) => cat.history(x.Retailer_ID).some((h) => h.SKU_ID === sku)).length / peers.length) : 0;
          return { sku, name: cat.label(sku), brand: p.Brand, price: p.Distributor_Billing_Price_INR, mrp: p.MRP_INR,
            margin: p.MRP_INR - p.Distributor_Billing_Price_INR, qty: sku === 'P011' ? 12 : 3, why, label, fromLabel: !!fromLabel, peerShare, outletType: r.Outlet_Type };
        }
      }
      return null;
    }

    /* "What sells most around here?" Products ranked by how many OTHER shops in the same city buy
     * them (then by their pieces a month), from Purchase_History: what Marico shops there really buy.
     * gaps = the best of those this shop does not keep yet and the distributor has (up to 3), each with a
     * small first quantity (half of what a typical shop there takes in a month, at least 3). */
    area(retailerId) {
      const cat = this.cat, r = cat.retailer(retailerId);
      const peers = [...cat.retailers.values()].filter((x) => x.City === r.City && x.Retailer_ID !== retailerId);
      const bySku = new Map();
      for (const x of peers) for (const h of cat.history(x.Retailer_ID)) {
        const c = bySku.get(h.SKU_ID) || { sku: h.SKU_ID, shops: 0, units: 0 };
        c.shops++; c.units += h.Average_Monthly_Quantity_Units;
        bySku.set(h.SKU_ID, c);
      }
      const ranked = [...bySku.values()].sort((a, b) => b.shops - a.shops || b.units - a.units);
      const bought = new Set(cat.history(retailerId).map((h) => h.SKU_ID));
      const stock = (sku) => cat.stockFor(r.Distributor_ID, sku).units;
      const gaps = ranked.filter((c) => !bought.has(c.sku) && stock(c.sku) > 0).slice(0, 3)
        .map((g) => ({ sku: g.sku, name: cat.label(g.sku), shops: g.shops, qty: Math.min(stock(g.sku), Math.max(3, Math.round(g.units / g.shops / 2))) }));
      return { place: r.City, peers: peers.length, top: ranked.slice(0, 3).map((c) => ({ sku: c.sku, name: cat.label(c.sku), shops: c.shops, has: bought.has(c.sku), inStock: stock(c.sku) > 0 })), gaps };
    }

    /* "Anything new?" There is no launch data, so: products this shop has never bought that shops of
     * the same type (Kirana, Mini-mart...) buy most, and the distributor has in stock. */
    newForShop(retailerId) {
      const cat = this.cat, r = cat.retailer(retailerId);
      const bought = new Set(cat.history(retailerId).map((h) => h.SKU_ID));
      const peers = [...cat.retailers.values()].filter((x) => x.Outlet_Type === r.Outlet_Type && x.Retailer_ID !== retailerId);
      return cat.products.filter((p) => !bought.has(p.SKU_ID) && cat.stockFor(r.Distributor_ID, p.SKU_ID).units > 0)
        .map((p) => {
          const buyers = peers.filter((x) => cat.history(x.Retailer_ID).some((h) => h.SKU_ID === p.SKU_ID));
          const monthly = buyers.reduce((s, x) => s + cat.history(x.Retailer_ID).find((h) => h.SKU_ID === p.SKU_ID).Average_Monthly_Quantity_Units, 0);
          return { sku: p.SKU_ID, name: cat.label(p.SKU_ID), share: peers.length ? Math.round(100 * buyers.length / peers.length) : 0,
            qty: Math.min(cat.stockFor(r.Distributor_ID, p.SKU_ID).units, Math.max(3, Math.round((buyers.length ? monthly / buyers.length : 6) / 2))), outletType: r.Outlet_Type };
        })
        .sort((a, b) => b.share - a.share).slice(0, 2);
    }

    /* Stock to watch, for the manager before calls start: for each distributor and product, the usual
     * order of every shop that is due for it, against the distributor's stock. Rows where it is short. */
    stockRisks() {
      const need = new Map();
      for (const p of this.callList()) if (!p.skip) for (const l of p.lines) if (l.due) {
        const k = p.distributor + '|' + l.sku;
        const x = need.get(k) || { dist: p.distributor, sku: l.sku, name: l.name, shops: 0, need: 0, stock: l.stock };
        x.shops++; x.need += l.usual;
        need.set(k, x);
      }
      return [...need.values()].filter((x) => x.need > x.stock).map((x) => Object.assign(x, { short: x.need - x.stock }))
        .sort((a, b) => b.short - a.short);
    }

    /* Today's call list: highest score first; do-not-call shops go to the bottom, marked "skip". */
    callList() {
      return [...this.cat.retailers.keys()].map((id) => this.plan(id))
        .sort((a, b) => (a.skip ? 1 : 0) - (b.skip ? 1 : 0) || b.score - a.score);
    }
  }

  return Planner;
});
