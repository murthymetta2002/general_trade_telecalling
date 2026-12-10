/* ------------------------------------------------------------------------------------------
 * engine/tools.js — the only way to change anything during a call
 *
 * The conversation (rule engine OR the AI model) never edits the order directly. It calls these
 * "tools", and each tool checks the business rules itself:
 *   - quantity must be a whole number of pieces and never above distributor stock
 *   - the order can only be confirmed after it was read back AND the retailer said yes
 *   - if anything changes after the read-back, it must be read back again
 *   - an order is placed once per call (a second "yes" does not create a duplicate)
 *   - discounts are never granted (the workbook has no discount data), only recorded
 * So even if the AI misunderstands something, it cannot break these rules.
 *
 * Every tool call is written to this.log, which the screen shows as the "tool log".
 * this.summary() is what would be sent to Marico's order system / CRM after the call.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.Tools = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  class Tools {
    // One Tools object per call, for one retailer.
    constructor(catalog, retailerId, opts) {
      this.cat = catalog;
      this.r = catalog.retailer(retailerId);
      this.dist = this.r.Distributor_ID;
      this.now = (opts && opts.now) || (() => new Date());
      this.callId = 'CALL-' + retailerId + '-' + Math.random().toString(36).slice(2, 8);
      this.log = [];
      this.state = {
        identity: 'unverified',      // unverified | verified | wrong_person | proxy
        cart: [],                    // [{sku, qty}]
        version: 0,                  // bumps on every cart change
        readBackVersion: null,       // version the retailer last heard read back
        order: null,                 // confirmed order record
        callback: null, complaint: [], human: null, dnc: false, insights: [], discountAsks: [], backorders: [],
        outcome: null,
      };
    }

    // Record a tool call (name, inputs, result) and return the result.
    _log(name, args, result) {
      this.log.push({ t: this.log.length + 1, tool: name, args, result });
      return result;
    }

    // Is the person on the phone the shop? 'yes' = owner, 'proxy' = staff/family placing the order,
    // 'wrong_person' = wrong number (then we share nothing about the shop: scenario CS15).
    verify_identity(answer) {
      this.state.identity = answer === 'yes' ? 'verified' : answer;
      return this._log('verify_identity', { answer }, { identity: this.state.identity });
    }

    // Private data (history, suggestions, prices for this shop) only after the person is verified.
    canDisclose() { return this.state.identity === 'verified' || this.state.identity === 'proxy'; }

    // Units the retailer's distributor has for this product.
    check_stock(sku) {
      const s = this.cat.stockFor(this.dist, sku);
      return this._log('check_stock', { sku }, { sku, units: s.units, status: s.status });
    }

    // Billing price (what the shop pays) and MRP (printed price) when the workbook has one.
    get_price(sku) {
      const p = this.cat.product(sku);
      return this._log('get_price', { sku }, { sku, billing: p.Distributor_Billing_Price_INR, mrp: p.MRP_INR || null, unit: p.Selling_Unit });
    }

    /* Add a product or change its quantity (CS04: 10 -> 15 replaces, it does not add up).
     * Refuses with a reason the dialogue turns into a sentence:
     *   out_of_stock (CS03), over_stock + how many are available (CS13), bad_quantity, below_moq. */
    set_line(sku, qty) {
      const p = this.cat.product(sku);
      if (!p) return this._log('set_line', { sku, qty }, { ok: false, error: 'unknown_sku' });
      if (!Number.isInteger(qty) || qty < 1) return this._log('set_line', { sku, qty }, { ok: false, error: 'bad_quantity' });
      if (qty < p.MOQ_Units) return this._log('set_line', { sku, qty }, { ok: false, error: 'below_moq', moq: p.MOQ_Units });
      const stock = this.cat.stockFor(this.dist, sku).units;
      if (stock <= 0) return this._log('set_line', { sku, qty }, { ok: false, error: 'out_of_stock', available: 0 });
      if (qty > stock) return this._log('set_line', { sku, qty }, { ok: false, error: 'over_stock', available: stock, asked: qty });
      const line = this.state.cart.find((l) => l.sku === sku);
      const before = line ? line.qty : 0;
      if (line) line.qty = qty; else this.state.cart.push({ sku, qty });
      this.state.version++;
      return this._log('set_line', { sku, qty }, { ok: true, before, after: qty, version: this.state.version });
    }

    // Take one product out of the order.
    remove_line(sku) {
      const i = this.state.cart.findIndex((l) => l.sku === sku);
      if (i < 0) return this._log('remove_line', { sku }, { ok: false, error: 'not_in_order' });
      this.state.cart.splice(i, 1);
      this.state.version++;
      return this._log('remove_line', { sku }, { ok: true, version: this.state.version });
    }

    // Empty the whole order ("cancel everything").
    clear_cart() {
      this.state.cart = [];
      this.state.version++;
      return this._log('clear_cart', {}, { ok: true, version: this.state.version });
    }

    // Order value at billing price.
    total() {
      return this.state.cart.reduce((s, l) => s + l.qty * this.cat.product(l.sku).Distributor_Billing_Price_INR, 0);
    }

    // The order as readable lines (name, quantity, price, amount) for the read-back and the screen.
    lines() {
      return this.state.cart.map((l) => {
        const p = this.cat.product(l.sku);
        return { sku: l.sku, name: this.cat.label(l.sku), qty: l.qty, unit: p.Selling_Unit, price: p.Distributor_Billing_Price_INR, amount: l.qty * p.Distributor_Billing_Price_INR };
      });
    }

    /* Read-back: remembers WHICH version of the order the retailer heard.
     * The version number goes up on every change, so confirm_order can tell if the order
     * changed after the read-back (CS17: correction -> read back again before confirming). */
    read_back() {
      this.state.readBackVersion = this.state.version;
      return this._log('read_back', {}, { version: this.state.version, lines: this.lines(), total: this.total() });
    }

    /* Place the order. All of these must be true, otherwise it refuses with the reason:
     *   a clear yes, a verified person, a non-empty order, the same version that was read back,
     *   and stock still enough. The idempotency key (call + version) stops duplicates if the
     *   order system is retried. Status stays "pending distributor" until the distributor accepts. */
    confirm_order(saidYes) {
      const s = this.state;
      const fail = (error) => this._log('confirm_order', { saidYes }, { ok: false, error });
      if (s.order) return this._log('confirm_order', { saidYes }, { ok: true, duplicate: true, order_id: s.order.order_id });
      if (!saidYes) return fail('no_explicit_yes');
      if (s.identity !== 'verified' && s.identity !== 'proxy') return fail('identity_not_verified');
      if (!s.cart.length) return fail('empty_order');
      if (s.readBackVersion !== s.version) return fail('order_changed_since_read_back');
      for (const l of s.cart) if (l.qty > this.cat.stockFor(this.dist, l.sku).units) return fail('stock_changed');
      s.order = {
        order_id: 'ORD-' + this.r.Retailer_ID + '-' + this.callId.slice(-6).toUpperCase(),
        idempotency_key: this.callId + ':v' + s.version,
        retailer_id: this.r.Retailer_ID, distributor_id: this.dist, lines: this.lines(), total_inr: this.total(),
        status: 'confirmed_pending_distributor', created_at: this.now().toISOString(), price_basis: 'Distributor_Billing_Price_INR',
      };
      s.outcome = 'order_placed';
      return this._log('confirm_order', { saidYes }, { ok: true, order_id: s.order.order_id, total: s.order.total_inr });
    }

    // Busy retailer (CS02) or owner away: remember when to call back. No order is pushed.
    schedule_callback(when, reason) {
      this.state.callback = { when: when || this.r.Preferred_Calling_Window, reason: reason || 'retailer_busy' };
      if (!this.state.outcome) this.state.outcome = 'callback';
      return this._log('schedule_callback', { when, reason }, this.state.callback);
    }

    // Complaint about a previous order (CS06). Logged even when it comes in the middle of an order.
    log_complaint(text, kind) {
      const c = { id: 'CMP-' + (this.state.complaint.length + 1), kind: kind || 'previous_order', text, status: 'open', route: 'distributor + sales officer' };
      this.state.complaint.push(c);
      return this._log('log_complaint', { kind, text }, c);
    }

    // Retailer wants a person (CS10): record it and route to the sales officer. Never refuse.
    request_human(text) {
      this.state.human = { requested: true, text, route: 'sales officer callback', when: this.r.Preferred_Calling_Window };
      if (!this.state.outcome) this.state.outcome = 'human_escalation';
      return this._log('request_human', { text }, this.state.human);
    }

    // "Do not call me again" (CS16): flag the number so the call list skips it from now on.
    set_dnc(text) {
      this.state.dnc = true;
      this.state.outcome = 'do_not_call';
      return this._log('set_dnc', { text }, { retailer_id: this.r.Retailer_ID, do_not_call: true });
    }

    // Useful market information, e.g. a competitor scheme (CS19). Sales teams read these later.
    log_insight(text, kind) {
      const i = { kind: kind || 'market', text };
      this.state.insights.push(i);
      return this._log('log_insight', { kind, text }, i);
    }

    // Discount asked (CS08). The workbook has no discount data, so nothing is granted: the ask is recorded
    // and passed to the sales officer.
    request_discount(text, sku) {
      const d = { text, sku: sku || null, granted: false, route: 'sales officer' };
      this.state.discountAsks.push(d);
      return this._log('request_discount', { text, sku }, d);
    }

    // Retailer wanted more than the stock: note the rest to follow up when stock arrives (CS13).
    log_backorder(sku, qty) {
      const b = { sku, qty, note: 'Follow up when distributor stock arrives' };
      this.state.backorders.push(b);
      return this._log('log_backorder', { sku, qty }, b);
    }

    // Close the call with an outcome (order_placed, callback, no_order, ...), keeping one set earlier.
    end_call(outcome) {
      if (!this.state.outcome) this.state.outcome = outcome || 'no_order';
      return this._log('end_call', { outcome }, { outcome: this.state.outcome });
    }

    // Everything a CRM / order system would receive at the end of the call.
    summary() {
      const s = this.state;
      return {
        call_id: this.callId, retailer_id: this.r.Retailer_ID, outcome: s.outcome, identity: s.identity, order: s.order,
        cart_unconfirmed: s.order ? [] : this.lines(), callback: s.callback, complaints: s.complaint, human: s.human,
        do_not_call: s.dnc, insights: s.insights, discount_requests: s.discountAsks, backorders: s.backorders,
      };
    }
  }

  return Tools;
});
