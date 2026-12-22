-- Score for real estate funds (0 to 1): average percentile of a low price-to-NAV and a high 12-month yield among
-- liquid FIIs. Simpler than the company score: the monthly report has no profitability or strength signals.
with liquid as (
    select ticker from {{ ref('stg_prices') }} group by ticker having avg(volume_brl) >= 1000000
)
select f.ticker,
    (percent_rank() over (order by f.p_vp desc) + percent_rank() over (order by f.dividend_yield)) / 2 as fii_score
from {{ ref('int_fii_match') }} f
join liquid using (ticker)
where f.p_vp > 0 and f.dividend_yield is not null
