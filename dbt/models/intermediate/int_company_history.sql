-- Five-year averages from annual reports, so one unusual year does not drive a fair-value reference.
-- At least three years are required.
with balance as (
    select cnpj, year(period_end) as y, account_code, account_name, value_brl
    from {{ ref('stg_cvm_statements') }}
    where doc = 'DFP' and statement = 'BPP' and month(period_end) = 12
),
equity as (
    select cnpj, y, value_brl as equity from balance
    where length(account_code) - length(replace(account_code, '.', '')) = 1
      and lower(strip_accents(account_name)) like 'patrimonio liquido%'
    qualify row_number() over (partition by cnpj, y order by account_code) = 1
),
income as (
    -- 3.11 for industrial companies; banks file the consolidated result by name on another line
    select cnpj, year(period_end) as y,
        coalesce(max(case when lower(strip_accents(account_name)) like 'lucro%consolidado%' then value_brl end),
                 max(case when account_code = '3.11' then value_brl end)) as net_income
    from {{ ref('stg_cvm_statements') }}
    where doc = 'DFP' and statement = 'DRE' and is_ytd and month(period_end) = 12
      and length(account_code) - length(replace(account_code, '.', '')) = 1
    group by cnpj, year(period_end)
),
dividends as (
    select cnpj, year(period_end) as y, abs(sum(value_brl)) as dividends
    from {{ ref('stg_cvm_statements') }}
    where doc = 'DFP' and statement = 'DFC' and is_ytd and month(period_end) = 12 and account_code like '6.03%'
    group by cnpj, year(period_end)
),
years as (
    select i.cnpj, i.y, i.net_income / e.equity as roe, coalesce(d.dividends, 0) as dividends
    from income i
    join equity e on e.cnpj = i.cnpj and e.y = i.y and e.equity > 0
    left join dividends d on d.cnpj = i.cnpj and d.y = i.y
    where i.net_income is not null
    qualify row_number() over (partition by i.cnpj order by i.y desc) <= 5
)
select cnpj, count(*) as years, avg(roe) as roe_5y, avg(dividends) as dividends_5y
from years
group by cnpj
having count(*) >= 3
