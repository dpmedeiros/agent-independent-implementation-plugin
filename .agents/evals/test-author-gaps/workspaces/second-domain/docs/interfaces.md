# Storefront prices: interfaces

The price service takes its collaborators as constructor arguments, so tests can supply their own.

## Price service

- `savePrice(staff, productId, pence)` resolves to `{ message }`.
- `productPage(productId)` resolves to `{ name, priceText, canAddToBasket }`.
- `openBasket(basketId)` resolves to `{ lines, totalPence }`. Each line may carry a `notice`.
- `addToBasket(basketId, productId, quantity)` resolves to `{ quantity, notice }`.
- `checkout(basketId)` resolves to `{ chargedPence }` or `{ basket }`.

## Collaborators

- `ProductRecords`: `find(productId)` resolves to the record or `null`. `updatePrice(productId, pence)` resolves once the row is committed.
- `PriceCache`: `get(productId)` resolves to a price or `null`. `put(productId, pence, ttlSeconds)` resolves once it is stored. `remove(productId)` resolves once it is gone.
- `PriceHistory`: `add(entry)` resolves once it is stored.
- `Baskets`: `load(basketId)` and `store(basket)`.
- `Clock`: `now()` returns the time.

Each asynchronous call rejects with an `Error` when its service gives an error or doesn't answer within two seconds.

## Tests

The project uses Vitest. Tests build the service with stand-ins for the collaborators and call its public methods.
