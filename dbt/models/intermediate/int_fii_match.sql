-- FII fundamentals matched to the B3 ticker by ISIN; when an ISIN maps to more than one fund, keep the one whose
-- NAV per share is closest to the market price.
with prices as (
    select ticker, close, isin from {{ ref('stg_prices') }}
    qualify row_number() over (partition by ticker order by trade_date desc) = 1
)
select p.ticker, f.isin, f.cnpj, f.nav_per_share, f.yield_on_nav_12m, f.fii_ref_date,
       p.close / nullif(f.nav_per_share, 0) as p_vp,
       f.yield_on_nav_12m * f.nav_per_share / nullif(p.close, 0) as dividend_yield
from {{ ref('stg_fii') }} f
join prices p on p.isin = f.isin
where f.nav_per_share > 0
qualify row_number() over (partition by p.ticker order by abs(ln(p.close / f.nav_per_share)), f.fii_ref_date desc) = 1
