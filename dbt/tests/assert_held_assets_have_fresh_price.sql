-- Every asset you hold must have an official close from the last 7 days of available data.
with last_day as (select max(trade_date) as d from {{ ref('stg_prices') }})
select ticker, price_date
from {{ ref('mart_portfolio') }}, last_day
where quantity > 0
  and (price_date is null or price_date < last_day.d - interval 7 day)
