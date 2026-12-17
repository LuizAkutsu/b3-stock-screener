select
    asset_class,
    sum(market_value_brl) as market_value_brl,
    sum(weight_pct) as weight_pct,
    sum(target_pct) as target_pct,
    sum(target_pct) - sum(weight_pct) as gap_pct
from {{ ref('mart_portfolio') }}
group by asset_class
order by market_value_brl desc
