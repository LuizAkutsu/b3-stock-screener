-- Revenue CAGR over the longest window available up to 5 years, from annual reports.
with annual as (
    select cnpj, year(period_end) as y, sum(value_brl) as revenue
    from {{ ref('stg_cvm_statements') }}
    where doc = 'DFP' and statement = 'DRE' and account_code = '3.01' and is_ytd and month(period_end) = 12
    group by cnpj, year(period_end)
),
ends as (
    select cnpj, max(y) as y_end, greatest(min(y), max(y) - 5) as y_start from annual group by cnpj
)
select
    e.cnpj,
    e.y_end - e.y_start as years,
    case when e.y_end - e.y_start >= 3 and b.revenue > 0 and a.revenue > 0
         then pow(a.revenue / b.revenue, 1.0 / (e.y_end - e.y_start)) - 1 end as revenue_cagr
from ends e
join annual a on a.cnpj = e.cnpj and a.y = e.y_end
join annual b on b.cnpj = e.cnpj and b.y = e.y_start
