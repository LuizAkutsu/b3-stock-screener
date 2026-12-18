-- Every listed stock and FII with official prices and CVM-based fundamentals: the public screener.
with last as (
    select ticker, short_name, bdi_code, close, trade_date
    from {{ ref('stg_prices') }}
    qualify row_number() over (partition by ticker order by trade_date desc) = 1
),
liquidity as (
    select ticker, avg(volume_brl) as avg_volume_brl from {{ ref('stg_prices') }} group by ticker
),
stocks as (
    select
        l.ticker, t.company as name,
        case when l.ticker like '%11' then 'Unit' else 'Stock' end as type,
        l.close, l.trade_date, q.avg_volume_brl,
        c.market_cap, c.p_l, c.p_vp, c.dividend_yield, c.roe, c.roic, c.ebit_margin, c.net_margin,
        c.revenue_cagr, c.net_debt_ebit, c.earnings_yield, c.enterprise_value, c.ttm_end, c.is_financial
    from last l
    join {{ ref('stg_cvm_tickers') }} t using (ticker)
    join {{ ref('int_company_fundamentals') }} c on c.cnpj = t.cnpj
    join liquidity q using (ticker)
    where l.bdi_code = '02' and regexp_matches(l.ticker, '^[A-Z0-9]{4}([3-8]|11)$') and c.market_cap > 0
),
fiis as (
    select
        l.ticker, l.short_name as name, 'FII' as type,
        l.close, l.trade_date, q.avg_volume_brl,
        null::double as market_cap, null::double as p_l, f.p_vp, f.dividend_yield,
        null::double as roe, null::double as roic, null::double as ebit_margin, null::double as net_margin,
        null::double as revenue_cagr, null::double as net_debt_ebit, null::double as earnings_yield,
        null::double as enterprise_value, f.fii_ref_date as ttm_end, false as is_financial
    from last l
    join {{ ref('int_fii_match') }} f using (ticker)
    join liquidity q using (ticker)
    where l.bdi_code = '12'
)
select * from stocks
union all
select * from fiis
