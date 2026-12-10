-- worker/schema.sql: the stand-in for a distributor's order system (Cloudflare D1, which is SQLite).
-- One row per confirmed order, plus the system's own copy of prices, shops and stock that every
-- order is checked against (filled by worker/seed.sql). Apply once:
--   npx wrangler d1 execute gt-orders --remote --file worker/schema.sql
--   npx wrangler d1 execute gt-orders --remote --file worker/seed.sql
CREATE TABLE IF NOT EXISTS orders (
  order_id        TEXT PRIMARY KEY,          -- ORD-R042-YUG1ZV, made by the agent at confirmation
  idempotency_key TEXT NOT NULL UNIQUE,      -- call + order version: a retried post cannot add a second order
  dms_ref         TEXT NOT NULL,             -- the receipt number the "distributor system" gives back
  retailer_id     TEXT NOT NULL,
  distributor_id  TEXT NOT NULL,
  total_inr       INTEGER NOT NULL,          -- at distributor billing price
  lines_json      TEXT NOT NULL,             -- [{sku, qty, price}]
  status          TEXT NOT NULL,             -- received_by_distributor
  created_at      TEXT NOT NULL,             -- when the retailer said yes (from the page)
  received_at     TEXT NOT NULL              -- when this system stored it
);
CREATE INDEX IF NOT EXISTS orders_by_time ON orders (received_at);

-- The masters the Worker checks each order against (from the workbook, see scripts/build_order_seed.js).
CREATE TABLE IF NOT EXISTS prices    (sku TEXT PRIMARY KEY, billing_price INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS retailers (retailer_id TEXT PRIMARY KEY, distributor_id TEXT NOT NULL);
-- Stock: units from the last stock feed, and how many of them confirmed orders have taken since.
-- The CHECK makes the database itself refuse an order that would take more than there is.
CREATE TABLE IF NOT EXISTS stock     (distributor_id TEXT NOT NULL, sku TEXT NOT NULL, units INTEGER NOT NULL,
                                      taken INTEGER NOT NULL DEFAULT 0, feed TEXT NOT NULL DEFAULT '',
                                      PRIMARY KEY (distributor_id, sku), CHECK (taken <= units));
