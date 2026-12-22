-- Every listed stock, unit, FII, ETF and BDR with its official price and liquidity; stocks and FIIs also get
-- CVM-based fundamentals. A ticker missing from the CVM reference form is matched to its company by the 4-letter
-- root shared by every class of the same company (BPAC3 / BPAC11, KLBN3 / KLBN4).
with last as (
    select ticker, short_name, bdi_code, close, trade_date
    from {{ ref('stg_prices') }}
    qualify row_number() over (partition by ticker order by trade_date desc) = 1
),
liquidity as (
    select ticker, avg(volume_brl) as avg_volume_brl from {{ ref('stg_prices') }} group by ticker
),
by_root as (
    select left(ticker, 4) as root, any_value(cnpj) as cnpj, any_value(company) as company
    from {{ ref('stg_cvm_tickers') }}
    group by left(ticker, 4)
    having count(distinct cnpj) = 1
),
company_of as (
    select l.ticker,
           coalesce(t.cnpj, r.cnpj) as cnpj,
           coalesce(t.company, r.company) as company
    from last l
    left join {{ ref('stg_cvm_tickers') }} t using (ticker)
    left join by_root r on r.root = left(l.ticker, 4)
),
typed as (
    select l.*,
        case
            when l.bdi_code = '12' then 'FII'
            when regexp_matches(l.ticker, '^[A-Z0-9]{4}3[2-5]$') then 'BDR'
            when l.bdi_code = '14' then 'ETF'
            when l.bdi_code = '02' and l.ticker like '%11' then 'Unit'
            when l.bdi_code = '02' and regexp_matches(l.ticker, '^[A-Z0-9]{4}[3-8]$') then 'Stock'
        end as type
    from last l
)
select
    t.ticker,
    coalesce(co.company, t.short_name) as name,
    t.type,
    t.close,
    t.trade_date,
    q.avg_volume_brl,
    c.market_cap,
    c.p_l,
    case when t.type = 'FII' then f.p_vp else c.p_vp end as p_vp,
    case when t.type = 'FII' then f.dividend_yield else c.dividend_yield end as dividend_yield,
    c.roe, c.roic, c.ebit_margin, c.net_margin, c.revenue_cagr, c.net_debt_ebit, c.net_debt_equity, c.earnings_yield,
    c.enterprise_value, c.gross_profitability, c.asset_growth,
    s.f_score, s.f_signals, s.value_score, s.profitability_score, s.strength_score,
    coalesce(s.quality_value_score, fs.fii_score) as quality_value_score, c.roe_5y, c.dividend_yield_5y,
    case when t.type = 'FII' then f.fii_ref_date else c.ttm_end end as ttm_end,
    coalesce(c.is_financial, false) as is_financial
from typed t
join liquidity q using (ticker)
left join company_of co using (ticker)
left join {{ ref('int_company_fundamentals') }} c
    on c.cnpj = co.cnpj and t.type in ('Stock', 'Unit')
left join {{ ref('int_company_score') }} s
    on s.cnpj = co.cnpj and t.type in ('Stock', 'Unit')
left join {{ ref('int_fii_match') }} f
    on f.ticker = t.ticker and t.type = 'FII'
left join {{ ref('int_fii_score') }} fs
    on fs.ticker = t.ticker and t.type = 'FII'
where t.type is not null
