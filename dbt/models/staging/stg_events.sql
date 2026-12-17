select
    event_id,
    event_date::date as event_date,
    direction,
    event_type,
    ticker,
    quantity,
    unit_price,
    amount_brl,
    event_type in ('dividend', 'jcp', 'income') as is_cash_income,
    broker
from {{ source('lake', 'investor_events') }}
qualify row_number() over (partition by event_id order by _loaded_at desc) = 1
