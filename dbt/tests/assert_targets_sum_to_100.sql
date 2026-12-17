-- The target list must add up to exactly 100%.
select sum(target_pct) as total
from {{ ref('assets') }}
having abs(sum(target_pct) - 1.0) > 0.0001
