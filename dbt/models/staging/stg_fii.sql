-- FII fundamentals, one row per (ISIN, fund) candidate: latest NAV per share and a robust 12-month yield.
-- The CVM monthly yield field carries junk (negative months, one-off spikes), so the 12-month yield is
-- 12 x the median of the positive months, on NAV. It is converted to a price basis downstream.
-- An ISIN can appear under more than one fund in the CVM registry; downstream keeps the fund whose NAV per
-- share is closest to the market price.
with monthly as (
    select cnpj, ref_date::date as ref_date, nav_per_share, dividend_yield_month
    from {{ source('lake', 'cvm_fii_monthly') }}
    qualify row_number() over (partition by cnpj, ref_date order by _loaded_at desc) = 1
),
latest as (
    select cnpj, max(ref_date) as last_ref from monthly group by cnpj
),
agg as (
    select m.cnpj, l.last_ref,
           max(case when m.ref_date = l.last_ref then m.nav_per_share end) as nav_per_share,
           12 * median(case when m.dividend_yield_month > 0 then m.dividend_yield_month end) as yield_on_nav_12m
    from monthly m join latest l using (cnpj)
    where m.ref_date > l.last_ref - interval 12 month
    group by m.cnpj, l.last_ref
),
registry as (
    select distinct cnpj, isin from {{ source('lake', 'cvm_fii_registry') }}
)
select r.isin, a.cnpj, a.nav_per_share, a.yield_on_nav_12m, a.last_ref as fii_ref_date
from agg a join registry r using (cnpj)
