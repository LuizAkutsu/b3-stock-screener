select
    cnpj,
    ref_date::date as ref_date,
    coalesce(on_shares, 0) - coalesce(on_treasury, 0) as on_outstanding,
    coalesce(pn_shares, 0) - coalesce(pn_treasury, 0) as pn_outstanding,
    total_shares
from {{ source('lake', 'cvm_share_count') }}
qualify row_number() over (partition by cnpj order by ref_date desc, version desc) = 1
