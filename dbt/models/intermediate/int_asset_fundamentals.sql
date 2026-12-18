-- One row per asset in the target list with the multiples the original sheet pulled from Fundamentus.
select
    a.ticker,
    a.asset_class,
    t.cnpj,
    c.market_cap,
    c.ttm_end,
    c.p_l,
    case when a.asset_class = 'FII' then fii.p_vp else c.p_vp end as p_vp,
    case when a.asset_class = 'FII' then fii.dividend_yield else c.dividend_yield end as dividend_yield,
    c.ebit_margin,
    c.net_margin,
    c.roic,
    c.roe,
    c.revenue_cagr
from {{ ref('assets') }} a
left join {{ ref('stg_cvm_tickers') }} t using (ticker)
left join {{ ref('int_company_fundamentals') }} c on c.cnpj = t.cnpj
left join {{ ref('int_fii_match') }} fii using (ticker)
