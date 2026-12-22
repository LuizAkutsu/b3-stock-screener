-- Fundamentals per company (CNPJ) from CVM filings and official B3 closes. Shared by the portfolio and the screener.
--   P/L = market cap / net income TTM       P/VP = market cap / parent equity
--   DY  = dividends + JCP paid TTM / market cap
--   ROE = net income TTM / parent equity    ROIC ~ EBIT TTM x (1 - 34%) / (total equity + gross debt)
--   EV  = market cap + gross debt - cash    earnings yield = EBIT TTM / EV (Greenblatt)
with prices as (
    select p.ticker, p.close,
           avg(p.volume_brl) over (partition by p.ticker) as avg_volume
    from {{ ref('stg_prices') }} p
    qualify row_number() over (partition by p.ticker order by p.trade_date desc) = 1
),
company_prices as (
    -- price of each share class: ON = ticker ending in 3, PN = 4, 5 or 6 (most traded). Every class traded on B3
    -- counts, matched by the 4-letter root, even when the CVM form lists only one of them.
    select t.cnpj,
        max(case when regexp_matches(p.ticker, '^[A-Z0-9]{4}3$') then p.close end) as on_price,
        arg_max(case when regexp_matches(p.ticker, '^[A-Z0-9]{4}[456]$') then p.close end,
                case when regexp_matches(p.ticker, '^[A-Z0-9]{4}[456]$') then p.avg_volume end) as pn_price
    from (select distinct cnpj, left(ticker, 4) as root from {{ ref('stg_cvm_tickers') }}) t
    join prices p on left(p.ticker, 4) = t.root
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
    -- Some companies file share counts in thousands and the file has no unit column. A price-to-book closer to zero
    -- than 0.02 does not happen in practice (negative equity included); when x1000 brings it into a sane range, the
    -- count was in thousands. When it does not, the count is unusable: no market cap, no multiples.
    select cnpj,
        case when equity_parent is null or equity_parent = 0 or abs(cap / equity_parent) >= 0.02 then 1
             when abs(cap * 1000 / equity_parent) between 0.02 and 50 then 1000 end as factor
    from raw_cap
),
company as (
    select
        s.cnpj,
        (s.on_outstanding * coalesce(cp.on_price, cp.pn_price)
          + s.pn_outstanding * coalesce(cp.pn_price, cp.on_price)) * sc.factor as market_cap,
        f.revenue_ttm, f.gross_profit_ttm, f.ebit_ttm, f.net_income_ttm, f.dividends_ttm, f.ttm_end,
        b.equity_parent, b.equity_total, b.gross_debt, b.cash, b.is_financial, b.total_assets, b.total_assets_1y,
        g.revenue_cagr, h.roe_5y, h.dividends_5y
    from {{ ref('stg_cvm_share_count') }} s
    join company_prices cp using (cnpj)
    join share_scale sc using (cnpj)
    left join {{ ref('int_company_ttm') }} f using (cnpj)
    left join {{ ref('int_company_balance') }} b using (cnpj)
    left join {{ ref('int_company_growth') }} g using (cnpj)
    left join {{ ref('int_company_history') }} h using (cnpj)
)
select
    cnpj,
    market_cap,
    ttm_end,
    market_cap / nullif(net_income_ttm, 0) as p_l,
    market_cap / nullif(equity_parent, 0) as p_vp,
    dividends_ttm / nullif(market_cap, 0) as dividend_yield,
    ebit_ttm / nullif(revenue_ttm, 0) as ebit_margin,
    net_income_ttm / nullif(revenue_ttm, 0) as net_margin,
    ebit_ttm * (1 - 0.34) / nullif(equity_total + gross_debt, 0) as roic,
    net_income_ttm / nullif(equity_parent, 0) as roe,
    revenue_cagr,
    roe_5y,
    dividends_5y / nullif(market_cap, 0) as dividend_yield_5y,
    coalesce(is_financial, false) as is_financial,
    market_cap + coalesce(gross_debt, 0) - coalesce(cash, 0) as enterprise_value,
    ebit_ttm / nullif(market_cap + coalesce(gross_debt, 0) - coalesce(cash, 0), 0) as earnings_yield,
    (coalesce(gross_debt, 0) - coalesce(cash, 0)) / nullif(ebit_ttm, 0) as net_debt_ebit,
    (coalesce(gross_debt, 0) - coalesce(cash, 0)) / nullif(equity_total, 0) as net_debt_equity,
    gross_profit_ttm / nullif(total_assets, 0) as gross_profitability,
    total_assets / nullif(total_assets_1y, 0) - 1 as asset_growth,
    net_income_ttm / nullif(market_cap, 0) as earnings_to_price,
    equity_parent / nullif(market_cap, 0) as book_to_market
from company
