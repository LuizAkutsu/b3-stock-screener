-- One row per asset in the target list with the multiples the original sheet pulled from Fundamentus,
-- now computed from CVM filings and official B3 closes.
--   P/L = market cap / net income TTM       P/VP = market cap / parent equity
--   DY  = dividends + JCP paid TTM / market cap
--   ROE = net income TTM / parent equity    ROIC ~ EBIT TTM x (1 - 34%) / (total equity + gross debt)
--   Mrg EBIT, Mrg Liq = EBIT, net income over revenue (TTM)   growth = revenue CAGR up to 5 years
with prices as (
    select p.ticker, p.close, p.isin,
           avg(p.volume_brl) over (partition by p.ticker) as avg_volume
    from {{ ref('stg_prices') }} p
    qualify row_number() over (partition by p.ticker order by p.trade_date desc) = 1
),
fii_match as (
    select f.*
    from {{ ref('stg_fii') }} f
    join prices p on p.isin = f.isin
    where f.nav_per_share > 0
    qualify row_number() over (partition by f.isin order by abs(ln(p.close / f.nav_per_share)), f.fii_ref_date desc) = 1
),
company_prices as (
    -- price of each share class of a company: ON = ticker ending in 3, PN = 4, 5 or 6 (most traded)
    select t.cnpj,
        max(case when regexp_matches(t.ticker, '^[A-Z0-9]{4}3$') then p.close end) as on_price,
        arg_max(case when regexp_matches(t.ticker, '^[A-Z0-9]{4}[456]$') then p.close end,
                case when regexp_matches(t.ticker, '^[A-Z0-9]{4}[456]$') then p.avg_volume end) as pn_price
    from {{ ref('stg_cvm_tickers') }} t
    join prices p using (ticker)
    group by t.cnpj
),
raw_cap as (
    select
        s.cnpj,
        s.on_outstanding * coalesce(cp.on_price, cp.pn_price)
          + s.pn_outstanding * coalesce(cp.pn_price, cp.on_price) as cap,
        b.equity_parent
    from {{ ref('stg_cvm_share_count') }} s
    join company_prices cp using (cnpj)
    left join {{ ref('int_company_balance') }} b using (cnpj)
),
share_scale as (
    -- Some companies file share counts in thousands and the file has no unit column. A price-to-book below 0.02
    -- does not happen in practice; when x1000 brings it into a sane range, the count was in thousands.
    select cnpj,
        case when equity_parent > 0 and cap / equity_parent < 0.02 and cap * 1000 / equity_parent between 0.02 and 50
             then 1000 else 1 end as factor
    from raw_cap
),
company as (
    select
        s.cnpj,
        (s.on_outstanding * coalesce(cp.on_price, cp.pn_price)
          + s.pn_outstanding * coalesce(cp.pn_price, cp.on_price)) * sc.factor as market_cap,
        f.revenue_ttm, f.ebit_ttm, f.net_income_ttm, f.dividends_ttm, f.ttm_end,
        b.equity_parent, b.equity_total, b.gross_debt,
        g.revenue_cagr
    from {{ ref('stg_cvm_share_count') }} s
    join company_prices cp using (cnpj)
    join share_scale sc using (cnpj)
    left join {{ ref('int_company_ttm') }} f using (cnpj)
    left join {{ ref('int_company_balance') }} b using (cnpj)
    left join {{ ref('int_company_growth') }} g using (cnpj)
)
select
    a.ticker,
    a.asset_class,
    t.cnpj,
    c.market_cap,
    c.ttm_end,
    c.market_cap / nullif(c.net_income_ttm, 0) as p_l,
    case when a.asset_class = 'FII' then p.close / nullif(fii.nav_per_share, 0)
         else c.market_cap / nullif(c.equity_parent, 0) end as p_vp,
    case when a.asset_class = 'FII' then fii.yield_on_nav_12m * fii.nav_per_share / nullif(p.close, 0)
         else c.dividends_ttm / nullif(c.market_cap, 0) end as dividend_yield,
    c.ebit_ttm / nullif(c.revenue_ttm, 0) as ebit_margin,
    c.net_income_ttm / nullif(c.revenue_ttm, 0) as net_margin,
    c.ebit_ttm * (1 - 0.34) / nullif(c.equity_total + c.gross_debt, 0) as roic,
    c.net_income_ttm / nullif(c.equity_parent, 0) as roe,
    c.revenue_cagr
from {{ ref('assets') }} a
left join prices p using (ticker)
left join {{ ref('stg_cvm_tickers') }} t using (ticker)
left join company c on c.cnpj = t.cnpj
left join fii_match fii on fii.isin = p.isin
