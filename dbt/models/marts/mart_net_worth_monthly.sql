-- Month-end net worth: exchange portfolio (positions x month-end close) + balances outside the exchange.
with months as (
    select distinct month from {{ ref('stg_balances') }}
),

month_end_price as (
    select m.month, p.ticker, p.close
    from months m
    join {{ ref('stg_prices') }} p
      on p.trade_date <= last_day(m.month)
    qualify row_number() over (partition by m.month, p.ticker order by p.trade_date desc) = 1
),

month_end_qty as (
    select m.month, h.ticker, h.quantity_after as quantity
    from months m
    join {{ ref('int_position_history') }} h
      on h.trade_date <= last_day(m.month)
    qualify row_number() over (partition by m.month, h.ticker order by h.trade_date desc, h.trade_id desc) = 1
),

exchange as (
    select q.month, sum(q.quantity * p.close) as exchange_brl
    from month_end_qty q
    join month_end_price p using (month, ticker)
    group by q.month
),

outside as (
    select month, sum(balance_brl) as outside_brl
    from {{ ref('stg_balances') }}
    group by month
)

select
    o.month,
    coalesce(e.exchange_brl, 0) as exchange_brl,
    o.outside_brl,
    coalesce(e.exchange_brl, 0) + o.outside_brl as net_worth_brl
from outside o
left join exchange e using (month)
order by o.month
