select ticker, trade_date as price_date, close as last_price
from {{ ref('stg_prices') }}
qualify row_number() over (partition by ticker order by trade_date desc) = 1
