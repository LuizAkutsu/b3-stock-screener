-- Ticker -> company, from the CVM reference form. A few companies leave the ticker blank or type an internal code
-- there; those are listed by hand in seeds/ticker_overrides.csv.
with form as (
    select cnpj, company, ticker
    from {{ source('lake', 'cvm_tickers') }}
    qualify row_number() over (partition by ticker order by ref_date desc, _loaded_at desc) = 1
)
select cnpj, company, ticker from form where ticker not in (select ticker from {{ ref('ticker_overrides') }})
union all
select cnpj, company, ticker from {{ ref('ticker_overrides') }}
