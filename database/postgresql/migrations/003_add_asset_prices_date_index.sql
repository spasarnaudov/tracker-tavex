-- One-off, hand-run migration for existing databases created before the
-- asset_prices.price_date index existed. Run once via psql, the same way as
-- 001_add_portfolio_asset_purchases.sql (see docs/database-operations.md).
-- Fresh installs never need this — schema/001_init_schema.sql already
-- reflects the target shape.
--
-- The index makes MAX(price_date) over all assets an index lookup instead of
-- a full table scan. CONCURRENTLY keeps the table writable while it is built,
-- so this file must not run inside a transaction.

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_asset_prices_price_date
    ON asset_prices (price_date);
