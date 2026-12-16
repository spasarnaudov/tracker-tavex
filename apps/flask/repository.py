from psycopg.rows import dict_row

from config import ROLE_MANAGER_USERNAME
from db import get_connection


USER_COLUMNS = """
    id,
    username,
    role,
    is_deleted,
    active_session_token,
    active_session_expires_at
"""


def _get_user(where_clause, value, with_password=False):
    columns = f"password_hash, {USER_COLUMNS}" if with_password else USER_COLUMNS

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {columns} FROM users WHERE {where_clause};", (value,))
            return cur.fetchone()


def get_user_by_id(user_id):
    return _get_user("id = %s", user_id)


def get_user_with_password_by_id(user_id):
    return _get_user("id = %s", user_id, with_password=True)


def get_user_by_username(username):
    return _get_user("LOWER(username) = LOWER(%s)", username, with_password=True)


def save_user(username, password_hash):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                INSERT INTO users (username, password_hash, role)
                VALUES (
                    %s,
                    %s,
                    CASE
                        WHEN LOWER(%s) = LOWER(%s) THEN 'admin'
                        ELSE 'user'
                    END
                )
                ON CONFLICT (username)
                DO UPDATE SET
                    password_hash = EXCLUDED.password_hash,
                    role = EXCLUDED.role
                RETURNING id, username, role;
            """, (username, password_hash, username, ROLE_MANAGER_USERNAME))
            user = cur.fetchone()

        conn.commit()

    return user


def create_user(username, password_hash):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                INSERT INTO users (username, password_hash, role)
                VALUES (%s, %s, 'user')
                ON CONFLICT (username) DO NOTHING
                RETURNING id, username, role;
            """, (username, password_hash))
            user = cur.fetchone()

        conn.commit()

    return user


def update_user_password(user_id, password_hash):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE users
                SET password_hash = %s
                WHERE id = %s;
            """, (password_hash, user_id))

        conn.commit()


def update_user_session(user_id, session_token, expires_at):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE users
                SET
                    active_session_token = %s,
                    active_session_expires_at = %s
                WHERE id = %s;
            """, (session_token, expires_at, user_id))

        conn.commit()


def record_user_login(user_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO user_login_history (user_id, username)
                SELECT id, username
                FROM users
                WHERE id = %s;
            """, (user_id,))

        conn.commit()


def clear_user_session(user_id, session_token=None):
    with get_connection() as conn:
        with conn.cursor() as cur:
            # Without a token, clear any session; with one, clear only that session.
            cur.execute("""
                UPDATE users
                SET
                    active_session_token = NULL,
                    active_session_expires_at = NULL
                WHERE id = %s
                    AND (%s::text IS NULL OR active_session_token = %s);
            """, (user_id, session_token or None, session_token or None))

        conn.commit()


def get_users():
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    users.id,
                    users.username,
                    users.role,
                    users.is_deleted,
                    users.created_at,
                    COUNT(user_login_history.id) AS login_count,
                    MAX(user_login_history.logged_in_at) AS last_login_at
                FROM users
                LEFT JOIN user_login_history
                    ON user_login_history.user_id = users.id
                GROUP BY users.id
                ORDER BY LOWER(users.username);
            """)
            return cur.fetchall()


def get_user_login_history():
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    user_login_history.id,
                    user_login_history.user_id,
                    user_login_history.username,
                    user_login_history.logged_in_at
                FROM user_login_history
                ORDER BY
                    user_login_history.logged_in_at DESC,
                    user_login_history.id DESC;
            """)
            return cur.fetchall()


def get_user_login_users():
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT known_users.username
                FROM (
                    SELECT username
                    FROM users
                    UNION
                    SELECT username
                    FROM user_login_history
                ) AS known_users
                ORDER BY LOWER(known_users.username);
            """)
            return [row["username"] for row in cur.fetchall()]


def deactivate_user_account(user_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE users
                SET
                    is_deleted = TRUE,
                    active_session_token = NULL,
                    active_session_expires_at = NULL
                WHERE id = %s
                    AND LOWER(username) != LOWER(%s)
                    AND is_deleted = FALSE
                RETURNING id;
            """, (user_id, ROLE_MANAGER_USERNAME))
            deactivated_user = cur.fetchone()

        conn.commit()

    return bool(deactivated_user)


def get_portfolio_holdings(user_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    assets.id AS asset_id,
                    assets.symbol,
                    assets.name,
                    COALESCE(purchase_totals.quantity, 0) AS quantity,
                    COALESCE(purchase_totals.cost_basis, 0) AS cost_basis,
                    COALESCE(portfolio_holdings.include_in_chart, FALSE) AS include_in_chart,
                    latest_prices.price_date,
                    latest_prices.price,
                    ROUND(
                        COALESCE(purchase_totals.quantity, 0)
                        * COALESCE(latest_prices.price, 0),
                        2
                    ) AS current_value,
                    ROUND(
                        COALESCE(purchase_totals.quantity, 0)
                        * COALESCE(latest_prices.price, 0)
                        - COALESCE(purchase_totals.cost_basis, 0),
                        2
                    ) AS profit,
                    CASE
                        WHEN COALESCE(purchase_totals.cost_basis, 0) > 0 THEN
                            ROUND(
                                (
                                    COALESCE(purchase_totals.quantity, 0) * COALESCE(latest_prices.price, 0)
                                    - purchase_totals.cost_basis
                                ) / purchase_totals.cost_basis * 100,
                                2
                            )
                        ELSE NULL
                    END AS profit_percent
                FROM assets
                JOIN asset_categories
                    ON asset_categories.id = assets.category_id
                LEFT JOIN portfolio_holdings
                    ON portfolio_holdings.asset_id = assets.id
                    AND portfolio_holdings.user_id = %s
                LEFT JOIN (
                    SELECT
                        asset_id,
                        SUM(quantity) AS quantity,
                        SUM(quantity * purchase_price) AS cost_basis
                    FROM portfolio_asset_purchases
                    WHERE user_id = %s
                    GROUP BY asset_id
                ) AS purchase_totals
                    ON purchase_totals.asset_id = assets.id
                LEFT JOIN LATERAL (
                    SELECT price_date, price
                    FROM asset_prices
                    WHERE asset_prices.asset_id = assets.id
                    ORDER BY price_date DESC
                    LIMIT 1
                ) AS latest_prices ON TRUE
                WHERE assets.symbol LIKE 'TAVEX-%%'
                    AND asset_categories.name != 'Gold buyback'
                ORDER BY assets.symbol, assets.name;
            """, (user_id, user_id))
            return cur.fetchall()


def save_holdings_chart_flags(user_id, chart_asset_ids):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE portfolio_holdings
                SET include_in_chart = (asset_id = ANY(%s))
                WHERE user_id = %s;
            """, (list(chart_asset_ids), user_id))

        conn.commit()


def get_asset_purchases(user_id, asset_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    portfolio_asset_purchases.id,
                    portfolio_asset_purchases.asset_id,
                    portfolio_asset_purchases.quantity,
                    portfolio_asset_purchases.purchase_price,
                    portfolio_asset_purchases.purchase_date,
                    portfolio_asset_purchases.receipt_filename IS NOT NULL AS has_receipt,
                    latest_prices.price AS current_price,
                    ROUND(
                        portfolio_asset_purchases.quantity
                        * (
                            COALESCE(latest_prices.price, portfolio_asset_purchases.purchase_price)
                            - portfolio_asset_purchases.purchase_price
                        ),
                        2
                    ) AS profit,
                    CASE
                        WHEN portfolio_asset_purchases.purchase_price > 0 THEN
                            ROUND(
                                (
                                    COALESCE(latest_prices.price, portfolio_asset_purchases.purchase_price)
                                    - portfolio_asset_purchases.purchase_price
                                ) / portfolio_asset_purchases.purchase_price * 100,
                                2
                            )
                        ELSE NULL
                    END AS profit_percent
                FROM portfolio_asset_purchases
                LEFT JOIN LATERAL (
                    SELECT price
                    FROM asset_prices
                    WHERE asset_prices.asset_id = portfolio_asset_purchases.asset_id
                    ORDER BY price_date DESC
                    LIMIT 1
                ) AS latest_prices ON TRUE
                WHERE portfolio_asset_purchases.user_id = %s
                    AND portfolio_asset_purchases.asset_id = %s
                ORDER BY portfolio_asset_purchases.purchase_date DESC, portfolio_asset_purchases.id DESC;
            """, (user_id, asset_id))
            return cur.fetchall()


def get_asset_purchase(user_id, purchase_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT id, asset_id, receipt_filename
                FROM portfolio_asset_purchases
                WHERE id = %s
                    AND user_id = %s;
            """, (purchase_id, user_id))
            return cur.fetchone()


def set_asset_purchase_receipt(user_id, purchase_id, filename):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                UPDATE portfolio_asset_purchases
                SET receipt_filename = %s
                WHERE id = %s
                    AND user_id = %s
                RETURNING id;
            """, (filename, purchase_id, user_id))
            updated = cur.fetchone()

        conn.commit()

    return updated is not None


def clear_asset_purchase_receipt(user_id, purchase_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                UPDATE portfolio_asset_purchases
                SET receipt_filename = NULL
                WHERE id = %s
                    AND user_id = %s
                RETURNING id;
            """, (purchase_id, user_id))
            updated = cur.fetchone()

        conn.commit()

    return updated is not None


def add_asset_purchase(user_id, asset_id, quantity, purchase_price, purchase_date):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                INSERT INTO portfolio_asset_purchases (
                    user_id, asset_id, quantity, purchase_price, purchase_date
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, asset_id, quantity, purchase_price, purchase_date;
            """, (user_id, asset_id, quantity, purchase_price, purchase_date))
            purchase = cur.fetchone()

            cur.execute("""
                INSERT INTO portfolio_holdings (user_id, asset_id, include_in_chart)
                VALUES (%s, %s, TRUE)
                ON CONFLICT (user_id, asset_id) DO NOTHING;
            """, (user_id, asset_id))

        conn.commit()

    return purchase


def update_asset_purchase(user_id, purchase_id, quantity, purchase_price, purchase_date):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                UPDATE portfolio_asset_purchases
                SET quantity = %s,
                    purchase_price = %s,
                    purchase_date = %s
                WHERE id = %s
                    AND user_id = %s
                RETURNING id, asset_id, quantity, purchase_price, purchase_date;
            """, (quantity, purchase_price, purchase_date, purchase_id, user_id))
            purchase = cur.fetchone()

        conn.commit()

    return purchase


def delete_asset_purchase(user_id, purchase_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                DELETE FROM portfolio_asset_purchases
                WHERE id = %s
                    AND user_id = %s
                RETURNING asset_id, receipt_filename;
            """, (purchase_id, user_id))
            deleted = cur.fetchone()

            if deleted:
                cur.execute("""
                    DELETE FROM portfolio_holdings
                    WHERE user_id = %s
                        AND asset_id = %s
                        AND NOT EXISTS (
                            SELECT 1
                            FROM portfolio_asset_purchases
                            WHERE portfolio_asset_purchases.user_id = %s
                                AND portfolio_asset_purchases.asset_id = %s
                        );
                """, (user_id, deleted["asset_id"], user_id, deleted["asset_id"]))

        conn.commit()

    return deleted


def get_portfolio_manual_items(user_id):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    id,
                    name,
                    quantity,
                    unit_price,
                    price_asset_id,
                    include_in_chart,
                    ROUND(
                        quantity * COALESCE(latest_linked_price.price, unit_price),
                        2
                    ) AS current_value
                FROM portfolio_manual_items AS manual_items
                LEFT JOIN LATERAL (
                    SELECT price
                    FROM asset_prices
                    WHERE asset_prices.asset_id = manual_items.price_asset_id
                    ORDER BY price_date DESC
                    LIMIT 1
                ) AS latest_linked_price ON TRUE
                WHERE manual_items.user_id = %s
                ORDER BY manual_items.id;
            """, (user_id,))
            return cur.fetchall()


def save_portfolio_manual_items(user_id, items):
    with get_connection() as conn:
        with conn.cursor() as cur:
            for item in items:
                item_id = item.get("id")
                name = item.get("name", "").strip()
                quantity = item.get("quantity", 0)
                unit_price = item.get("unit_price", 0)
                price_asset_id = item.get("price_asset_id")
                include_in_chart = (
                    item.get("include_in_chart", False)
                    and quantity > 0
                )
                should_delete = item.get("delete", False)

                if item_id and (should_delete or not name):
                    cur.execute("""
                        DELETE FROM portfolio_manual_items
                        WHERE id = %s
                            AND user_id = %s;
                    """, (item_id, user_id))
                    continue

                if item_id:
                    cur.execute("""
                        UPDATE portfolio_manual_items
                        SET name = %s,
                            quantity = %s,
                            unit_price = %s,
                            price_asset_id = %s,
                            include_in_chart = %s
                        WHERE id = %s
                            AND user_id = %s;
                    """, (
                        name,
                        quantity,
                        unit_price,
                        price_asset_id,
                        include_in_chart,
                        item_id,
                        user_id,
                    ))
                    continue

                if name:
                    cur.execute("""
                        INSERT INTO portfolio_manual_items (
                            user_id, name, quantity, unit_price,
                            price_asset_id, include_in_chart
                        )
                        VALUES (%s, %s, %s, %s, %s, %s);
                    """, (
                        user_id,
                        name,
                        quantity,
                        unit_price,
                        price_asset_id,
                        include_in_chart,
                    ))

        conn.commit()


def snapshot_portfolio_manual_item_prices(price_date):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO portfolio_manual_item_prices (
                    manual_item_id,
                    price_date,
                    price
                )
                SELECT id, %s, unit_price
                FROM portfolio_manual_items
                WHERE price_asset_id IS NULL
                ON CONFLICT (manual_item_id, price_date)
                DO UPDATE SET price = EXCLUDED.price;
            """, (price_date,))
            imported_count = cur.rowcount

        conn.commit()

    return imported_count


def get_portfolio_history(user_id, start_date=None, end_date=None, interval="hourly"):
    if interval == "recorded":
        group_expression = "price_date"
    elif interval == "daily":
        group_expression = "DATE_TRUNC('day', price_date)::date"
    elif interval == "weekly":
        group_expression = "DATE_TRUNC('week', price_date)::date"
    else:
        group_expression = "DATE_TRUNC('hour', price_date)"

    # Kept linear in the number of points: purchases are summed with one JOIN,
    # and the last known value is carried forward with window functions
    # instead of a lookup per point.
    query = """
        WITH asset_period_avg_prices AS (
            SELECT
                {group_expression} AS price_date,
                asset_prices.asset_id,
                AVG(asset_prices.price) AS price
            FROM portfolio_holdings
            JOIN asset_prices
                ON asset_prices.asset_id = portfolio_holdings.asset_id
            WHERE portfolio_holdings.user_id = %(user_id)s
                AND portfolio_holdings.include_in_chart = TRUE
                AND (%(end)s::timestamp IS NULL OR asset_prices.price_date <= %(end)s::timestamp)
            GROUP BY {group_expression}, asset_prices.asset_id
        ),
        asset_period_prices AS (
            SELECT
                prices.price_date,
                prices.price,
                SUM(purchases.quantity) AS quantity,
                SUM(purchases.quantity * purchases.purchase_price) AS cost_basis
            FROM asset_period_avg_prices AS prices
            JOIN portfolio_asset_purchases AS purchases
                ON purchases.user_id = %(user_id)s
                AND purchases.asset_id = prices.asset_id
                AND purchases.purchase_date <= prices.price_date
            GROUP BY prices.price_date, prices.asset_id, prices.price
            HAVING SUM(purchases.quantity) > 0
        ),
        tavex_history AS (
            SELECT price_date, SUM(quantity * price) AS value, SUM(cost_basis) AS cost_basis
            FROM asset_period_prices
            GROUP BY price_date
        ),
        manual_period_prices AS (
            SELECT
                {group_expression} AS price_date,
                items.id AS manual_item_id,
                items.quantity,
                AVG(item_prices.price) AS price
            FROM portfolio_manual_items AS items
            JOIN portfolio_manual_item_prices AS item_prices
                ON item_prices.manual_item_id = items.id
            WHERE items.quantity > 0
                AND items.user_id = %(user_id)s
                AND items.include_in_chart = TRUE
                AND items.price_asset_id IS NULL
                AND (%(end)s::timestamp IS NULL OR item_prices.price_date <= %(end)s::timestamp)
            GROUP BY {group_expression}, items.id, items.quantity

            UNION ALL

            SELECT
                {linked_group_expression} AS price_date,
                items.id AS manual_item_id,
                items.quantity,
                AVG(asset_prices.price) AS price
            FROM portfolio_manual_items AS items
            JOIN asset_prices
                ON asset_prices.asset_id = items.price_asset_id
            WHERE items.quantity > 0
                AND items.user_id = %(user_id)s
                AND items.include_in_chart = TRUE
                AND items.price_asset_id IS NOT NULL
                AND (%(end)s::timestamp IS NULL OR asset_prices.price_date <= %(end)s::timestamp)
            GROUP BY {linked_group_expression}, items.id, items.quantity
        ),
        manual_history AS (
            SELECT price_date, SUM(quantity * price) AS value
            FROM manual_period_prices
            GROUP BY price_date
        ),
        combined AS (
            SELECT
                dates.price_date,
                tavex_history.value AS tavex_value,
                tavex_history.cost_basis AS tavex_cost_basis,
                manual_history.value AS manual_value
            FROM (
                SELECT price_date FROM tavex_history
                UNION
                SELECT price_date FROM manual_history
            ) AS dates
            LEFT JOIN tavex_history ON tavex_history.price_date = dates.price_date
            LEFT JOIN manual_history ON manual_history.price_date = dates.price_date
        ),
        -- Carry the last known value forward: each non-NULL value starts a new group.
        grouped AS (
            SELECT
                *,
                COUNT(tavex_value) OVER (ORDER BY price_date) AS tavex_group,
                COUNT(manual_value) OVER (ORDER BY price_date) AS manual_group
            FROM combined
        ),
        portfolio_totals AS (
            SELECT
                price_date,
                COALESCE(MAX(tavex_value) OVER (PARTITION BY tavex_group), 0) AS tavex_value,
                COALESCE(MAX(tavex_cost_basis) OVER (PARTITION BY tavex_group), 0) AS tavex_cost_basis,
                COALESCE(MAX(manual_value) OVER (PARTITION BY manual_group), 0) AS manual_value
            FROM grouped
        )
        SELECT
            price_date,
            ROUND(tavex_value + manual_value, 2) AS value,
            ROUND(tavex_value - tavex_cost_basis, 2) AS profit,
            CASE
                WHEN tavex_cost_basis > 0 THEN
                    ROUND((tavex_value - tavex_cost_basis) / tavex_cost_basis * 100, 2)
                ELSE NULL
            END AS profit_percent
        FROM portfolio_totals
        WHERE (%(start)s::timestamp IS NULL OR price_date >= %(start)s::timestamp)
            AND (%(end)s::timestamp IS NULL OR price_date <= %(end)s::timestamp)
        ORDER BY price_date;
    """.format(
        group_expression=group_expression,
        linked_group_expression=group_expression.replace(
            "price_date",
            "asset_prices.price_date",
        ),
    )

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, {"user_id": user_id, "start": start_date, "end": end_date})
            return cur.fetchall()


def get_gold_buyback_assets():
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT
                    assets.id,
                    assets.name,
                    latest_prices.price
                FROM assets
                JOIN asset_categories
                    ON asset_categories.id = assets.category_id
                LEFT JOIN LATERAL (
                    SELECT price
                    FROM asset_prices
                    WHERE asset_prices.asset_id = assets.id
                    ORDER BY price_date DESC
                    LIMIT 1
                ) AS latest_prices ON TRUE
                WHERE asset_categories.name = 'Gold buyback'
                ORDER BY assets.name;
            """)
            return cur.fetchall()


def import_asset_prices_by_name(products, price_date):
    imported_count = 0
    missing_products = []

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            for product in products:
                price = product.get("buy_price_eur")

                if not price:
                    missing_products.append(product["name"])
                    continue

                cur.execute("""
                    SELECT id
                    FROM assets
                    WHERE LOWER(name) = LOWER(%s);
                """, (product["name"],))
                asset = cur.fetchone()

                if not asset:
                    missing_products.append(product["name"])
                    continue

                cur.execute("""
                    INSERT INTO asset_prices (asset_id, price_date, price)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (asset_id, price_date)
                    DO UPDATE SET price = EXCLUDED.price;
                """, (
                    asset["id"],
                    price_date,
                    price,
                ))
                imported_count += 1

        conn.commit()

    return {
        "imported_count": imported_count,
        "missing_products": missing_products,
    }


def import_assets_from_products(products):
    imported_count = 0
    skipped_count = 0

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            for product in products:
                cur.execute("""
                    SELECT id
                    FROM assets
                    WHERE LOWER(name) = LOWER(%s);
                """, (product["name"],))

                if cur.fetchone():
                    skipped_count += 1
                    continue

                category_name = product.get("category_name") or "Gold"

                cur.execute("""
                    INSERT INTO asset_categories (name)
                    VALUES (%s)
                    ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                    RETURNING id;
                """, (category_name,))
                category = cur.fetchone()

                cur.execute("""
                    SELECT COALESCE(MAX(id), 0) + 1 AS next_id
                    FROM assets;
                """)
                next_asset_id = cur.fetchone()["next_id"]
                symbol = f"TAVEX-{next_asset_id:03d}"

                cur.execute("""
                    INSERT INTO assets (symbol, name, category_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (symbol) DO NOTHING
                    RETURNING id;
                """, (
                    symbol,
                    product["name"],
                    category["id"],
                ))

                if cur.fetchone():
                    imported_count += 1

        conn.commit()

    return {
        "imported_count": imported_count,
        "skipped_count": skipped_count,
    }


def get_chart_assets():
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT id, symbol, name
                FROM assets
                ORDER BY assets.symbol;
            """)
            return cur.fetchall()


def get_latest_price_date(asset_id=None):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if asset_id is None:
                cur.execute("""
                    SELECT MAX(price_date) AS latest_price_date
                    FROM asset_prices;
                """)
            else:
                cur.execute("""
                    SELECT MAX(price_date) AS latest_price_date
                    FROM asset_prices
                    WHERE asset_id = %s;
                """, (asset_id,))
            result = cur.fetchone()
            return result["latest_price_date"] if result else None


def get_asset_prices(asset_id, start_date=None, end_date=None, interval="daily"):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if interval == "recorded":
                group_expression = "price_date"
            elif interval == "hourly":
                group_expression = "DATE_TRUNC('hour', price_date)"
            elif interval == "weekly":
                group_expression = "DATE_TRUNC('week', price_date)::date"
            elif interval == "monthly":
                group_expression = "DATE_TRUNC('month', price_date)::date"
            else:
                group_expression = "DATE_TRUNC('day', price_date)::date"

            query = """
                SELECT
                    {group_expression} AS price_date,
                    ROUND(AVG(price), 2) AS price
                FROM asset_prices
                WHERE asset_id = %s
                    AND (%s::timestamp IS NULL OR price_date >= %s::timestamp)
                    AND (%s::date IS NULL OR price_date < (%s::date + INTERVAL '1 day'))
                GROUP BY {group_expression}
                ORDER BY {group_expression};
            """.format(group_expression=group_expression)

            cur.execute(query, (
                asset_id,
                start_date,
                start_date,
                end_date,
                end_date,
            ))
            return cur.fetchall()
