# Parking fees

`parking.fees.fee_cents(entry, exit, member=False, lost_ticket=False)` returns the fee in whole cents.
`entry` and `exit` are naive `datetime` values.

1. A stay of 15 minutes or less is free.
2. A longer stay costs 255 cents for every started hour, counted from entry.
3. Each 24-hour period, counted from entry, costs at most 1999 cents.
4. Members pay 10% less than the fee the rules above give. Fractions of a cent are dropped.
5. A lost ticket costs a flat 3500 cents, however long the stay and whether or not the person is a member.
6. An `exit` earlier than `entry` raises `ValueError`, lost ticket or not.
