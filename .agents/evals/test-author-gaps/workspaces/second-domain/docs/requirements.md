# Storefront prices: requirements

The storefront sells products from one warehouse. Staff edit prices in the back office. Shoppers see them on product pages and in the basket.

## Terms

- **Product record:** the row for a product in the shop database. It holds the name, price, tax class and whether the product is on sale to the public.
- **Price cache:** a shared cache of prices by product ID. Every storefront server uses it.

## Amounts

- **A1.** A price is a whole number of pence from 1 to 1,000,000.
- **A2.** Show a price in pounds with two decimal places and a thousands separator, such as `£1,250.00`.
- **A3.** Prices include tax. The basket shows the tax portion of each line, rounded half up to a penny.
- **A4.** The tax rate is 20% for the `standard` class, 5% for `reduced` and 0% for `zero`.

## Editing a price

- **E1.** Only staff with the `pricing` permission may change a price. Anyone else gets `You can't change prices.` and nothing changes.
- **E2.** A price outside A1 is refused with `Enter a price from £0.01 to £10,000.00.` and nothing changes.
- **E3.** Saving a price updates the product record and the price cache. The editor then shows `Price saved.`
- **E4.** Saving the price a product already has is allowed. It gives the same answer.
- **E5.** Each saved change adds a line to the price history: who, when, the old price and the new one.

## Product page

- **P1.** The page takes the price from the price cache. If the cache has none, it reads the product record and puts that price in the cache.
- **P2.** A cached price expires after 10 minutes.
- **P3.** Shoppers see a new price on the next page load after it is saved.
- **P4.** A product that isn't on sale to the public shows `Not available` and no price.
- **P5.** The page always loads. When there is no price to show, it shows `Price unavailable` and hides the `Add to basket` button.

## Basket

- **B1.** A line shows the product name, quantity, unit price and line total.
- **B2.** The basket uses the current price each time it is opened. If a price changed since the product was added, the line says `Price changed from £<old> to £<new>`.
- **B3.** A quantity is from 1 to 20. Adding beyond 20 leaves 20 and shows `You can buy up to 20 of each product.`
- **B4.** Checkout charges the total the basket last showed. If a price has changed since then, checkout stops and shows the basket again.

## Out of scope

- Discount codes and multi-buy offers.
- Currencies other than pounds.
- Scheduled price changes.
