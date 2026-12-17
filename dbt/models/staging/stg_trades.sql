-- Overlapping B3 exports produce the same trade_id; keep one.
select
    trade_id,
    trade_date::date as trade_date,
    side,
    ticker,
    quantity,
    price,
    amount_brl,
    case when side = 'buy' then quantity else -quantity end as signed_quantity,
    broker
from {{ source('lake', 'investor_trades') }}
qualify row_number() over (partition by trade_id order by _loaded_at desc) = 1
