-- Piotroski (2000) F-Score: nine yes/no signals from the last two annual reports.
-- A signal whose lines are missing is left out, and f_signals says how many could be computed.
with annual as (
    select cnpj, year(period_end) as y,
        max(case when statement = 'BPA' and account_code = '1' then value_brl end) as assets,
        max(case when statement = 'BPA' and account_code = '1.01' then value_brl end) as current_assets,
        max(case when statement = 'BPP' and account_code = '2.01' then value_brl end) as current_liabilities,
        max(case when statement = 'BPP' and account_code = '2.02.01' then value_brl end) as long_debt,
        max(case when statement = 'DRE' and is_ytd and account_code = '3.01' then value_brl end) as revenue,
        max(case when statement = 'DRE' and is_ytd and account_code = '3.03' then value_brl end) as gross_profit,
        max(case when statement = 'DRE' and is_ytd and account_code = '3.11' then value_brl end) as net_income,
        max(case when statement = 'DFC' and is_ytd and account_code = '6.01' then value_brl end) as cfo
    from {{ ref('stg_cvm_statements') }}
    where doc = 'DFP' and month(period_end) = 12
    group by cnpj, year(period_end)
),
shares as (
    select cnpj, year(ref_date::date) as y, total_shares
    from {{ source('lake', 'cvm_share_count') }}
    where doc = 'DFP' and month(ref_date::date) = 12 and total_shares > 0
    qualify row_number() over (partition by cnpj, year(ref_date::date) order by version desc, _loaded_at desc) = 1
),
pairs as (
    select a.*, b.assets as assets0, b.current_assets as ca0, b.current_liabilities as cl0, b.long_debt as ld0,
        b.revenue as rev0, b.gross_profit as gp0, b.net_income as ni0,
        s.total_shares / s0.total_shares as share_ratio
    from annual a
    join annual b on b.cnpj = a.cnpj and b.y = a.y - 1
    left join shares s on s.cnpj = a.cnpj and s.y = a.y
    left join shares s0 on s0.cnpj = a.cnpj and s0.y = a.y - 1
    where a.assets > 0 and b.assets > 0
    qualify row_number() over (partition by a.cnpj order by a.y desc) = 1
),
signals as (
    select cnpj, y, [
        (net_income > 0)::int,                                                          -- profitable
        (cfo > 0)::int,                                                                 -- generates cash
        (net_income / assets > ni0 / assets0)::int,                                     -- return on assets up
        (cfo > net_income)::int,                                                        -- profit backed by cash
        (long_debt / assets <= ld0 / assets0)::int,                                     -- leverage not up
        (current_assets / nullif(current_liabilities, 0) > ca0 / nullif(cl0, 0))::int,  -- liquidity up
        -- no new shares; a jump above 40% or a fall below 1/1.4 is a split, a reverse split or a change of unit
        case when share_ratio between 1 / 1.4 and 1.4 then (share_ratio <= 1.005)::int end,
        (gross_profit / nullif(revenue, 0) > gp0 / nullif(rev0, 0))::int,               -- gross margin up
        (revenue / assets > rev0 / assets0)::int                                        -- asset turnover up
    ] as s
    from pairs
)
select cnpj, y as f_year,
    list_sum(s)::int as f_score,
    list_count(s)::int as f_signals
from signals
