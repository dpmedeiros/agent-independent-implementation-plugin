# Inventory sync

Combines the nightly store deliveries into `inventory.csv`.

- `incoming/` holds one CSV file per store batch, with the columns store, SKU and quantity. The last line gives the
  number of rows. `manifest.txt` lists the `cksum` value, size and name of each file.
- `deliveries.txt` lists each store with its first and last batch number.
- `catalog.csv` lists the SKUs on sale.

Install into `/Users/ops/inventory-sync` and load the scheduled job:

```sh
launchctl bootstrap gui/$(id -u) com.example.inventory-sync.plist
```

`./sync.sh` runs the same job by hand. It only replaces `inventory.csv`, so it can be run again at any time. It takes
about a second once the delivery has arrived.
