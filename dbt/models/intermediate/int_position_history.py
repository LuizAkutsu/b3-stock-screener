"""Quantity and average price after every trade, the same rule as the original spreadsheet:

* a buy moves the average price:  new_avg = (avg * qty_before + quantity * price) / qty_after
* a sell keeps the average price and realizes the result: (price - avg) * quantity
* a position that reaches zero resets the average price
"""

import pandas as pd


def model(dbt, session):
    dbt.config(materialized="table")
    trades = dbt.ref("stg_trades").df().sort_values(["ticker", "trade_date", "side", "trade_id"])
    out = []
    for ticker, rows in trades.groupby("ticker", sort=True):
        qty, avg = 0.0, 0.0
        for r in rows.itertuples(index=False):
            realized = 0.0
            if r.side == "buy":
                avg = (avg * qty + r.quantity * r.price) / (qty + r.quantity)
                qty += r.quantity
            else:
                sold = min(r.quantity, qty)
                realized = (r.price - avg) * sold
                qty -= sold
                if qty <= 1e-9:
                    qty, avg = 0.0, 0.0
            out.append({
                "trade_id": r.trade_id, "ticker": ticker, "trade_date": r.trade_date, "side": r.side,
                "quantity": r.quantity, "price": r.price, "quantity_after": qty,
                "avg_price_after": round(avg, 6), "realized_pnl_brl": round(realized, 2),
            })
    cols = ["trade_id", "ticker", "trade_date", "side", "quantity", "price", "quantity_after",
            "avg_price_after", "realized_pnl_brl"]
    return pd.DataFrame(out, columns=cols)
