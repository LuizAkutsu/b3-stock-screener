-- Current portfolio vs target: the base of "Escolha de aporte".
with last_state as (
    select *
    from {{ ref('int_position_history') }}
    qualify row_number() over (partition by ticker order by trade_date desc, trade_id desc) = 1
),

income as (
    select ticker, sum(amount_brl) as cash_income_brl
    from {{ ref('stg_events') }}
    where is_cash_income
    group by ticker
),

realized as (
    select ticker, sum(realized_pnl_brl) as realized_pnl_brl
    from {{ ref('int_position_history') }}
    group by ticker
),

positions as (
    select
        a.ticker,
        a.asset_class,
        a.block,
        a.sector,
        a.target_pct,
        coalesce(s.quantity_after, 0) as quantity,
        coalesce(s.avg_price_after, 0) as avg_price,
        p.last_price,
        p.price_date,
        coalesce(s.quantity_after, 0) * p.last_price as market_value_brl,
        coalesce(i.cash_income_brl, 0) as cash_income_brl,
        coalesce(r.realized_pnl_brl, 0) as realized_pnl_brl
    from {{ ref('assets') }} a
    left join last_state s using (ticker)
    left join {{ ref('int_latest_prices') }} p using (ticker)
    left join income i using (ticker)
    left join realized r using (ticker)
),

totals as (select sum(market_value_brl) as portfolio_brl from positions)

select
    positions.*,
    market_value_brl / nullif(portfolio_brl, 0) as weight_pct,
    target_pct - market_value_brl / nullif(portfolio_brl, 0) as gap_pct,
    (target_pct - market_value_brl / nullif(portfolio_brl, 0)) * portfolio_brl as gap_brl,
    case when avg_price > 0 then last_price / avg_price - 1 end as price_vs_avg_pct,
    case when avg_price > 0 then (last_price - avg_price) * quantity end as unrealized_pnl_brl
from positions, totals
