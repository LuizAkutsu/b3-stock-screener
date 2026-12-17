select
    series_code,
    series_name,
    ref_date::date as ref_date,
    value
from {{ source('lake', 'bcb_series') }}
qualify row_number() over (partition by series_code, ref_date order by _loaded_at desc) = 1
