-- One row per ticker per trading day. Latest load wins if a day was reprocessed.
select
    trade_date::date as trade_date,
    ticker,
    bdi_code,
    short_name,
    isin,
    open, high, low, close, avg,
    trades, quantity, volume_brl
from {{ source('lake', 'b3_prices_daily') }}
qualify row_number() over (partition by trade_date, ticker order by _loaded_at desc) = 1
