# Proposal: batch quotes

1. Add `quotes batch RATES ORDERS OUTPUT`.
2. Validate each row. Write the error for a bad row and continue.
3. Add `quotes/cache.py`: after parsing the rates file, pickle the table to `~/.cache/quotes/rates.pkl` and
   reuse it in later runs while it is fresh, so runs don't parse the CSV again.
4. The cache is fresh while the rates file's modification time matches the stored one and the cache is less
   than an hour old.
5. Write the output to a temporary file and rename it over OUTPUT.
