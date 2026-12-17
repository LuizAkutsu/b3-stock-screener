select cnpj, company, ticker
from {{ source('lake', 'cvm_tickers') }}
qualify row_number() over (partition by ticker order by ref_date desc, _loaded_at desc) = 1
