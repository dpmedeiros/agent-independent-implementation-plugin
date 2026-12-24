# Parcel quotes: requirements

The quote service works out the price and delivery date for one parcel. The caller sends everything about the parcel in the request. The service keeps nothing between requests.

## Request

- **Q1.** A request holds the weight in grams, the length, width and height in whole centimetres, the service (`standard` or `express`), the postcode area and the time of collection.
- **Q2.** The weight is a whole number from 1 to 30,000. Each side is a whole number from 1 to 150. Outside these, answer `{ error: 'invalid parcel' }`.
- **Q3.** An unknown service answers `{ error: 'unknown service' }`. When the parcel is invalid as well, answer `invalid parcel`.

## Price

- **P1.** The volumetric weight in grams is length times width times height, divided by 5 and rounded up to a whole gram.
- **P2.** The chargeable weight is the larger of the actual weight and the volumetric weight.
- **P3.** `standard` costs 350p up to and including 2,000 g of chargeable weight. Each further 1,000 g, or part of it, adds 60p.
- **P4.** `express` costs twice the `standard` price.
- **P5.** Postcode areas `HS`, `KW` and `ZE` add 500p after P4. The area is in capitals. Any other value has no surcharge.

## Delivery date

- **D1.** `standard` takes three working days and `express` takes one. Counting starts on the day after collection.
- **D2.** A collection at or after 16:00 counts as collected on the next day. The time in the request is UK local time.
- **D3.** Working days are Monday to Friday, except public holidays.
- **D4.** The delivery date is the last working day counted, written `YYYY-MM-DD`.
- **D5.** If the holiday calendar gives an error, answer `{ error: 'try again later' }` and no price.

## Answer

- **A1.** A valid request answers `{ pricePence, deliveryDate }`.
- **A2.** When a request is invalid, don't call the holiday calendar.

## Out of scope

- Insurance and signed delivery.
- Parcels to addresses outside the UK.
