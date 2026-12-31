# Review findings on the proposal

- R1 (blocking): two edits within the file system's timestamp resolution, or a restore that keeps the old
  modification time, leave the cache serving old rates.
- R2 (blocking): the cache is keyed by nothing, so a run with a different RATES path reads another file's table.
- R3 (blocking): two runs at once can read a half-written rates.pkl.
- R4 (major): a truncated or incompatible rates.pkl makes every later run fail until someone deletes it.
- R5 (major): unpickling a file in a user-writable directory executes whatever was put there.
- R6 (minor): the one-hour expiry is unexplained and untested.
