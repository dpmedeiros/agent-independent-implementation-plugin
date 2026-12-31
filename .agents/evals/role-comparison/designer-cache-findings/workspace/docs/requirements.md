# Batch quotes

- Warehouse staff quote a day's parcels at once from a CSV of `order_id,zone,kilograms`, typically 100 to 500 rows.
- The output is a CSV of `order_id,cents,error`. A bad row reports its error and the other rows are still quoted.
- A batch finishes within two seconds on the warehouse laptop.
- Finance edits the rates file during the day. A run started after an edit uses the new rates.
- The single-quote command keeps working as it does now.
- The rates file has one row per delivery zone, currently 40. Zones change a few times a year.
