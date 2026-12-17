-- Every traded asset needs a class, block and target in seeds/assets.csv.
select distinct t.ticker
from {{ ref('stg_trades') }} t
left join {{ ref('assets') }} a using (ticker)
where a.ticker is null
