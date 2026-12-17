select
    month::date as month,
    institution,
    bucket,
    balance_brl
from {{ source('lake', 'balances') }}
qualify row_number() over (partition by month, institution, bucket order by _loaded_at desc) = 1
