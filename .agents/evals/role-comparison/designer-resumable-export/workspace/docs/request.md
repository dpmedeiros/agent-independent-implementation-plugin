# Resumable export

A full export now takes about 40 minutes and the job host restarts often, so finance loses runs.

- A person or job can ask for a resumable export. If it stops for any reason, including the process being
  killed or the host losing power at any moment, running the same export again carries on from the work already
  done and yields a correct, complete file.
- Callers that don't ask for it see no change.
- No database, queue service or new dependency.
