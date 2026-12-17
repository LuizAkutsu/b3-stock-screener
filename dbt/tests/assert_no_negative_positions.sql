-- Selling more than you hold means a missing trade in the export.
select * from {{ ref('int_position_history') }} where quantity_after < 0
