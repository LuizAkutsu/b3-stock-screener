-- Latest balance sheet per company. Equity is found by name, because banks and insurers use a different chart
-- of accounts (equity at 2.07 or 2.08 instead of 2.03).
with latest as (
    select cnpj, max(period_end) as period_end
    from {{ ref('stg_cvm_statements') }}
    where statement in ('BPA', 'BPP')
    group by cnpj
),
lines as (
    select s.*
    from {{ ref('stg_cvm_statements') }} s
    join latest l on l.cnpj = s.cnpj and l.period_end = s.period_end
    where s.statement in ('BPA', 'BPP')
),
equity_line as (
    select cnpj, account_code, value_brl
    from lines
    where statement = 'BPP'
      and length(account_code) - length(replace(account_code, '.', '')) = 1
      and lower(strip_accents(account_name)) like 'patrimonio liquido%'
    qualify row_number() over (partition by cnpj order by account_code) = 1
),
minority as (
    select l.cnpj, sum(l.value_brl) as value_brl
    from lines l join equity_line e on e.cnpj = l.cnpj and l.account_code like e.account_code || '.%'
    where lower(strip_accents(l.account_name)) like '%nao controladores%'
    group by l.cnpj
)
select
    l.cnpj,
    max(l.period_end) as balance_date,
    max(case when l.statement = 'BPA' and l.account_code = '1' then l.value_brl end) as total_assets,
    max(p.value_brl) as total_assets_1y,
    max(e.value_brl) as equity_total,
    -- banks and insurers file equity outside 2.03 (another chart of accounts)
    coalesce(max(e.account_code) <> '2.03', false) as is_financial,
    max(e.value_brl) - coalesce(max(m.value_brl), 0) as equity_parent,
    coalesce(sum(case when l.statement = 'BPP' and l.account_code in ('2.01.04', '2.02.01') then l.value_brl end), 0)
        as gross_debt,
    coalesce(sum(case when l.statement = 'BPA' and l.account_code in ('1.01.01', '1.01.02') then l.value_brl end), 0)
        as cash
from lines l
left join equity_line e on e.cnpj = l.cnpj
left join minority m on m.cnpj = l.cnpj
left join (
    select cnpj, period_end, max(value_brl) as value_brl
    from {{ ref('stg_cvm_statements') }}
    where statement = 'BPA' and account_code = '1'
    group by cnpj, period_end
) p
    on p.cnpj = l.cnpj
   and p.period_end = last_day((l.period_end - interval 1 year)::date)
group by l.cnpj
