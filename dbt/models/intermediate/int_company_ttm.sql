-- Trailing-twelve-month flows per company, from the latest filing:
--   year-end filing  -> the annual figure
--   quarterly filing -> YTD(this year) + annual(last year) - YTD(same quarter last year)
-- Net income is found by name: industrial companies file it at 3.11, banks at 3.09.
with named as (
    select *,
        length(account_code) - length(replace(account_code, '.', '')) as depth,
        lower(strip_accents(account_name)) as name
    from {{ ref('stg_cvm_statements') }}
),
lines as (
    select cnpj, doc, period_end, is_ytd,
        case
            when statement = 'DRE' and account_code = '3.01' then 'revenue'
            when statement = 'DRE' and account_code = '3.03' then 'gross_profit'
            when statement = 'DRE' and account_code = '3.05' then 'ebit'
            when statement = 'DRE' and depth = 1 and name like 'lucro%consolidado%' then 'net_income_total'
            when statement = 'DRE' and account_code = '3.11' then 'net_income_code'
            when statement = 'DRE' and depth = 2 and name like '%controladora%'
                 and name not like '%nao controlador%' then 'net_income_parent'
            when statement = 'DFC' and account_code like '6.03%' then 'dividends_paid'
        end as metric,
        value_brl
    from named
    where is_ytd and statement in ('DRE', 'DFC')
),
by_period as (
    select cnpj, period_end, metric,
           case when metric = 'dividends_paid' then abs(sum(value_brl)) else sum(value_brl) end as value
    from lines
    where metric is not null
    group by cnpj, period_end, metric
    -- some filings leave the controlling-shareholders line at zero: treat it as missing, so the consolidated
    -- result is used for the whole twelve months instead of mixing the two
    having not (metric = 'net_income_parent' and sum(value_brl) = 0)
),
latest as (
    select cnpj, max(period_end) as period_end
    from by_period where metric = 'revenue'
    group by cnpj
),
ttm as (
    select l.cnpj, l.period_end, cur.metric,
        case
            when month(l.period_end) = 12 then cur.value
            else cur.value + annual.value - prior.value
        end as value
    from latest l
    join by_period cur on cur.cnpj = l.cnpj and cur.period_end = l.period_end
    left join by_period annual
        on annual.cnpj = l.cnpj and annual.metric = cur.metric
       and annual.period_end = make_date(year(l.period_end) - 1, 12, 31)
    left join by_period prior
        on prior.cnpj = l.cnpj and prior.metric = cur.metric
       and prior.period_end = (l.period_end - interval 1 year)::date
)
select
    cnpj,
    period_end as ttm_end,
    max(case when metric = 'revenue' then value end) as revenue_ttm,
    max(case when metric = 'gross_profit' then value end) as gross_profit_ttm,
    max(case when metric = 'ebit' then value end) as ebit_ttm,
    coalesce(max(case when metric = 'net_income_parent' then value end),
             max(case when metric = 'net_income_total' then value end),
             max(case when metric = 'net_income_code' then value end)) as net_income_ttm,
    coalesce(max(case when metric = 'dividends_paid' then value end), 0) as dividends_ttm
from ttm
group by cnpj, period_end
