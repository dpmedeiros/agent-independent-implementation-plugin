---
name: trip-costs
description: Add up what a trip cost and say who owes whom. Use when the user has receipts of a trip to share between people.
---

# Trip costs

1. List every receipt: the date, what it was for, the amount, the currency and who paid.
2. Convert each amount to euros. The exchange-rates skill writes `rates.txt`, with one line for each currency that says how much of it one euro buys, such as `SEK 11.20`. Multiply the amount by that rate, and round to cents.
3. Add up the euros and divide them by the number of people. Compare each person's share with what they paid.
4. Show the receipts as a table, as in `example.md`, then the fewest payments that settle everything.
