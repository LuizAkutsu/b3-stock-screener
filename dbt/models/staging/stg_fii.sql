-- FII fundamentals keyed by ISIN: latest NAV per share and trailing-12-month dividend yield.
with monthly as (
    select cnpj, ref_date::date as ref_date, nav_per_share, dividend_yield_month
    from {{ source('lake', 'cvm_fii_monthly') }}
    qualify row_number() over (partition by cnpj, ref_date order by _loaded_at desc) = 1
),
latest as (
    select cnpj, max(ref_date) as last_ref from monthly group by cnpj
),
agg as (
    select m.cnpj,
           max(case when m.ref_date = l.last_ref then m.nav_per_share end) as nav_per_share,
           sum(m.dividend_yield_month) as dividend_yield_12m,
           l.last_ref
    from monthly m join latest l using (cnpj)
    where m.ref_date > l.last_ref - interval 12 month
    group by m.cnpj, l.last_ref
),
registry as (
    select cnpj, isin from {{ source('lake', 'cvm_fii_registry') }}
    qualify row_number() over (partition by isin order by ref_date desc) = 1
)
select r.isin, a.cnpj, a.nav_per_share, a.dividend_yield_12m, a.last_ref as fii_ref_date
from agg a join registry r using (cnpj)
