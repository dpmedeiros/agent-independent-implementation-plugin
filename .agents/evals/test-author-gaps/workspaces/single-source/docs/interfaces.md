# Parcel quotes: interfaces

- `quote(request, calendar)` resolves to an answer as described in the requirements.
- `request` is `{ weightGrams, lengthCm, widthCm, heightCm, service, postcodeArea, collectedAt }`. `collectedAt` is text such as `2026-03-02T15:59`.
- `calendar.isPublicHoliday(date)` resolves to `true` or `false` for a `YYYY-MM-DD` date. It rejects with an `Error` when the calendar service gives an error or doesn't answer within two seconds.

## Tests

The project uses Vitest. Tests call `quote` with a stand-in calendar.
