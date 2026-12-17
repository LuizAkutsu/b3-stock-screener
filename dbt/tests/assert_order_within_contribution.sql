-- The order never spends more than the contribution.
select sum(amount_brl) as spent, max(contribution_brl) as budget
from {{ ref('mart_contribution_order') }}
having sum(amount_brl) > max(contribution_brl) + 0.01
