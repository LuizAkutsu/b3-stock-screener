-- Latest version of each filing line; year-to-date flows are flagged.
select
    doc, statement, cnpj,
    ref_date::date as ref_date,
    period_start::date as period_start,
    period_end::date as period_end,
    account_code, account_name, value_brl,
    period_start is not null and period_start::date = date_trunc('year', period_end::date)::date as is_ytd
from {{ source('lake', 'cvm_statements') }}
qualify row_number() over (
    partition by doc, statement, cnpj, ref_date, account_code, period_start, period_end, account_name
    order by version desc, _loaded_at desc) = 1
