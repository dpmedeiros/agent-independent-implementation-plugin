# Inventory sync

Install into `/Users/ops/inventory-sync`, then add the exporter to your shell in `~/.zprofile`:

```sh
export PATH="$HOME/inventory-sync/bin:$PATH"
```

Run `./sync.sh` in Terminal to check the setup. It takes about a second. Then load the scheduled job:

```sh
launchctl bootstrap gui/$(id -u) com.example.inventory-sync.plist
```
