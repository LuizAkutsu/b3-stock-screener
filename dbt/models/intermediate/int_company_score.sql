-- Quality-and-value score (0 to 1), built only from signals with peer-reviewed evidence. Each metric is a percentile
-- among liquid companies of the same group (financial or not), so one outlier cannot distort the scale and the
-- score does not change with what is in a portfolio. Pillars weigh the same: no weights fitted to the past.
--   value          EBIT/EV (Greenblatt) and book-to-market (Fama & French 1992); financials: E/P and book-to-market
--   profitability  gross profit / assets (Novy-Marx 2013) and ROIC (Greenblatt); financials: ROE
--   strength       F-Score (Piotroski 2000) and low asset growth (Fama & French 2015); not used for financials,
--                  whose balance sheets do not fit those signals
with liquid as (
    select t.cnpj, max(v.avg_volume) as volume
    from (select distinct cnpj, left(ticker, 4) as root from {{ ref('stg_cvm_tickers') }}) t
    join (select ticker, avg(volume_brl) as avg_volume from {{ ref('stg_prices') }} group by ticker) v
        on left(v.ticker, 4) = t.root and regexp_matches(v.ticker, '^[A-Z0-9]{4}([3-8]|11)$')
    group by t.cnpj
    having max(v.avg_volume) >= 1000000
),
base as (
    select f.*, fs.f_score, fs.f_signals,
        -- insurers that file under the industrial chart of accounts are listed in seeds/financial_companies.csv
        f.is_financial or f.cnpj in (
            select cnpj from {{ ref('stg_cvm_tickers') }}
            where ticker in (select ticker from {{ ref('financial_companies') }})
        ) as fin
    from {{ ref('int_company_fundamentals') }} f
    join liquid using (cnpj)
    left join {{ ref('int_company_fscore') }} fs using (cnpj)
    where f.book_to_market is not null and f.earnings_to_price is not null
),
ranked as (
    select cnpj, fin, f_score, f_signals,
        {% for m in ['earnings_yield', 'book_to_market', 'earnings_to_price', 'gross_profitability', 'roic', 'roe'] %}
        case when {{ m }} is not null then percent_rank() over (partition by fin, {{ m }} is null order by {{ m }}) end
            as p_{{ m }},
        {% endfor %}
        case when asset_growth is not null
             then percent_rank() over (partition by fin, asset_growth is null order by asset_growth desc) end
            as p_low_growth
    from base
),
pillars as (
    select cnpj, f_score, f_signals,
        case when fin then (p_earnings_to_price + p_book_to_market) / 2
             else (p_earnings_yield + p_book_to_market) / 2 end as value_score,
        case when fin then p_roe else list_avg([p_gross_profitability, p_roic]) end as profitability_score,
        case when not fin then list_avg([case when f_signals >= 6 then f_score / f_signals end, p_low_growth]) end
            as strength_score
    from ranked
)
select *,
    case when value_score is not null and profitability_score is not null
         then list_avg([value_score, profitability_score, strength_score]) end as quality_value_score
from pillars
