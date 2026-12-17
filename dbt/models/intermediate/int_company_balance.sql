-- Latest balance sheet lines per company.
with latest as (
    select cnpj, max(period_end) as period_end
    from {{ ref('stg_cvm_statements') }}
    where statement in ('BPA', 'BPP')
    group by cnpj
)
select
    s.cnpj,
    l.period_end as balance_date,
    sum(case when s.account_code = '2.03' then s.value_brl end) as equity_total,
    sum(case when s.account_code = '2.03' then s.value_brl end)
      - coalesce(sum(case when s.account_code = '2.03.09' then s.value_brl end), 0) as equity_parent,
    coalesce(sum(case when s.account_code in ('2.01.04', '2.02.01') then s.value_brl end), 0) as gross_debt,
    coalesce(sum(case when s.account_code in ('1.01.01', '1.01.02') then s.value_brl end), 0) as cash
from {{ ref('stg_cvm_statements') }} s
join latest l on l.cnpj = s.cnpj and l.period_end = s.period_end
where s.statement in ('BPA', 'BPP')
group by s.cnpj, l.period_end
