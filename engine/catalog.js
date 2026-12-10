/* ------------------------------------------------------------------------------------------
 * engine/catalog.js — the agent's "memory" of the official data
 *
 * What it does: loads data/data.json once and answers simple questions about it:
 *   - which product is SKU P001?          product('P001')
 *   - how many units does D003 have?      stockFor('D003', 'P001')
 *   - what has retailer R010 bought?      history('R010')
 *   - which product did "Parachute 500 ml" mean?   match({...})
 *
 * Why it matters: every price and stock number the agent speaks comes from here, never from
 * an AI model. That is how we guarantee the agent cannot invent a price or promise stock.
 * ------------------------------------------------------------------------------------------ */

// This wrapper lets the same file run in the browser (window.GT.Catalog) and in Node tests (require).
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.Catalog = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* Turns a pack text into numbers we can compare.
   * "500 ml" -> base 500 (ml), "1 litre" -> base 1000 (ml), "1 kg" -> base 1000 (g).
   * Using one base unit means "1 litre" and "1000 ml" are recognised as the same pack. */
  function parsePack(pack) {
    const m = String(pack).toLowerCase().match(/([\d.]+)\s*(ml|litre|liter|l|kg|g)\b/);
    if (!m) return { amount: null, unit: null, base: null };
    const amount = parseFloat(m[1]);
    const unit = m[2];
    if (unit === 'ml') return { amount, unit, base: amount, kind: 'vol' };
    if (unit === 'l' || unit === 'litre' || unit === 'liter') return { amount, unit: 'litre', base: amount * 1000, kind: 'vol' };
    if (unit === 'kg') return { amount, unit, base: amount * 1000, kind: 'wt' };
    return { amount, unit: 'g', base: amount, kind: 'wt' };
  }

  class Catalog {
    // Build quick lookup tables once, so every later question is a single map lookup.
    constructor(data) {
      this.data = data;
      this.asOf = data.meta.as_of;   // the data's "today" (2026-11-20)
      this.products = data.products.map((p) => Object.assign({}, p, { pack: parsePack(p.Pack_Size) }));
      this.bySku = new Map(this.products.map((p) => [p.SKU_ID, p]));
      this.retailers = new Map(data.retailers.map((r) => [r.Retailer_ID, r]));
      this.stock = new Map();        // key "D001|P001" -> inventory row
      for (const row of data.inventory) this.stock.set(row.Distributor_ID + '|' + row.SKU_ID, row);
      this.historyBy = new Map();    // retailer id -> list of purchase-history rows
      for (const h of data.history) {
        if (!this.historyBy.has(h.Retailer_ID)) this.historyBy.set(h.Retailer_ID, []);
        this.historyBy.get(h.Retailer_ID).push(h);
      }
    }

    product(sku) { return this.bySku.get(sku) || null; }
    retailer(id) { return this.retailers.get(id) || null; }
    history(id) { return this.historyBy.get(id) || []; }

    // The name the agent says out loud, e.g. "Parachute Coconut Oil 500 ml" (never the SKU code).
    label(sku) { const p = this.product(sku); return p ? p.Product_Name + ' ' + p.Pack_Size : sku; }

    // The short name said in a conversation, as a salesperson would: "Parachute 500 ml",
    // "Nihar Naturals 200 ml" (the plain coconut oil is what the brand name means on its own).
    // Every short name is still unique; the order panel keeps the full label.
    // Returns { short, prefix, size }: prefix is the name without the pack ("Parachute"), used to
    // say several packs of one product together ("Parachute 500 ml 12 and 200 ml 8").
    spoken(sku) {
      const p = this.product(sku);
      if (!p) return null;
      const prefix = p.Product_Name.replace(/ Coconut Oil$/, '');
      return { short: prefix + ' ' + p.Pack_Size, prefix, size: p.Pack_Size };
    }
    // Full label -> spoken form, for names already written into a line's parameters.
    spokenByLabel(label) {
      if (!this._spoken) {
        this._spoken = new Map();
        for (const p of this.products) this._spoken.set(this.label(p.SKU_ID), this.spoken(p.SKU_ID));
      }
      return this._spoken.get(label) || null;
    }

    // Stock of one product at the retailer's distributor. A product the distributor does not list counts as 0.
    stockFor(distributorId, sku) {
      const row = this.stock.get(distributorId + '|' + sku);
      if (!row) return { units: 0, status: 'Not listed', known: false };
      return { units: row.Available_Stock_Units, status: row.Stock_Status, known: true, updated: row.Last_Updated };
    }

    /* Find the product(s) a retailer is talking about.
     * q = { brand, line, category, size, small, large } — filled in by the language understanding.
     * Result:
     *   []            nothing fits (or a size that does not exist) -> agent lists the real sizes
     *   [one]         exactly one product -> safe to use
     *   [several]     e.g. "Parachute" has 200 ml / 500 ml / 1 litre -> agent asks which one
     *   {pick, list}  "small Parachute" -> agent proposes the smallest and asks to confirm (scenario CS12) */
    match(q) {
      let list = this.products;
      if (q.brand) list = list.filter((p) => p.Brand === q.brand);
      if (q.line) {
        // product line, e.g. "gold" in "Saffola Gold", "serum" in "Livon Serum"
        const byLine = list.filter((p) => p.Product_Name.toLowerCase().includes(q.line));
        if (byLine.length) list = byLine; else if (q.brand) list = [];
      } else if (q.brand === 'Parachute' || q.brand === 'Saffola') {
        // Shopkeepers say "Parachute" for the coconut oil and "Saffola" for the cooking oil.
        const core = list.filter((p) => (q.brand === 'Parachute' ? p.Product_Name === 'Parachute Coconut Oil' : p.Category.toLowerCase() === 'edible oil'));
        if (core.length) list = core;
      }
      if (q.category) {
        let byCat = list.filter((p) => p.Category.toLowerCase() === q.category);
        // Plain "coconut oil" means the plain oils (Parachute / Nihar), not the Jasmine or Aloe hair oils.
        if (q.category === 'coconut oil' && !q.line) {
          const plain = byCat.filter((p) => /coconut oil/i.test(p.Product_Name));
          if (plain.length) byCat = plain;
        }
        if (byCat.length) list = byCat;
      }
      if (!q.brand && !q.line && !q.category) return [];
      if (q.size && q.size.base) {
        const exact = list.filter((p) => p.pack.base === q.size.base && p.pack.kind === q.size.kind);
        return exact; // empty when the size does not exist: we never round to a "nearby" pack
      }
      if ((q.small || q.large) && list.length > 1) {
        const sorted = list.slice().sort((a, b) => a.pack.base - b.pack.base);
        return { pick: q.small ? sorted[0] : sorted[sorted.length - 1], list: sorted };
      }
      return list;
    }

    /* Alternatives when a product is out of stock: first other packs of the same product,
     * then the same brand and category. Only products the distributor actually has. */
    substitutes(distributorId, sku, max) {
      const p = this.product(sku);
      if (!p) return [];
      const inStock = (x) => x.SKU_ID !== sku && this.stockFor(distributorId, x.SKU_ID).units > 0;
      const samePack = this.products.filter((x) => x.Product_Name === p.Product_Name && inStock(x));
      const sameLine = this.products.filter((x) => x.Brand === p.Brand && x.Category === p.Category && x.Product_Name !== p.Product_Name && inStock(x));
      return samePack.concat(sameLine).slice(0, max || 2).map((x) => x.SKU_ID);
    }
  }

  Catalog.parsePack = parsePack;
  return Catalog;
});
