# Reserve and record a review round

The coordinator runs the [counter](../scripts/review_counter.py) from a trusted plugin revision using Python 3.
Apply the [round policy](review.md#limit-review-rounds) and verify the review is still needed.
Assigned reviewers return their verdict to the coordinator.

## Use the same counter across coordinators

Before initialization or dispatch, establish one canonical absolute SQLite path in trusted project configuration
or the protected handoff. Use the recorded path across clients even if their home directories differ. For first
use, create the state directory with mode `0700` if needed. Use coordinator-controlled directories and check that
the state directory and database path are free of symlinks. Keep state on a local filesystem outside the checkout,
plugin installation, reviewer reach and any public or candidate-controlled directory. Hold dispatch if coordinators
cannot establish or access the same database.

Use the work ID already assigned in the trusted work record. For a GitHub pull request with no earlier ID, use
`github:<host>:<repository-id>:pr:<number>` with the lowercase GitHub hostname, the stable numeric repository ID
from that host and the pull request number. Other work requires a repository-qualified ID assigned in a trusted
record. Establish and record the exact ID before any coordinator runs `init` or dispatches. Keep it across clients,
revisions, rebases and handoffs, including when work first becomes a pull request. Hold dispatch if the work ID
is ambiguous or trusted records disagree. Use `implementation`, `integration`, `design` or `security` for the
review type. Keep IDs and evidence references free of secrets and candidate content.

Run each command with the same prefix, where `COMMAND` stands for the subcommand and its arguments.

```sh
python3 -I "$trusted_plugin_root/skills/independent-implementation/scripts/review_counter.py" \
  --db "$review_db" --work "$review_work" --type "$review_type" COMMAND
```

- Run `status` for an existing counter. Run `init` with the applicable overrides (`--regular N`, `--extra N`,
  `--total N`) only for a work and type confirmed to have no prior dispatch or counter.
  Reconcile with trusted review records. Before dispatch, compare the reported `limits` with the effective trusted
  policy, including the lowest applicable total ceiling. Hold if history is missing, conflicts with the database
  or predates it. The limits are fixed at initialization. If the tool or database fails, or trusted limits change,
  hold and report the problem. Preserve the original database, work ID and history.
- Read `used` as confirmed starts and `remaining` as the unused automatic allowance. `next` is `regular`, `focused`,
  `blocked` or `stop`. `active` identifies the held request, its state and its session if confirmed.
  A `status` result grants no dispatch.

## Dispatch and close

1. Use `reserve REQUEST` with a fresh unique request ID after qualifying the reviewer or runner. Only the coordinator
   that observed the successful reservation and its `grant` may send that request once. Bind the ID to the runner
   invocation, exact candidate and scope in the protected review record. Check for a newly recorded verdict before
   sending. A `regular` grant allows an otherwise permitted first round, full or early focused. Every later round
   is focused whatever the grant, unless the user authorizes another full review. A `focused` grant permits
   only the focused scope. If the response is lost, a reservation fails or the scope is insufficient, hold dispatch
   and reconcile.
2. Once trusted runner evidence confirms the review started, run `start REQUEST SESSION` using that session ID.
   Record the terminal outcome and available verdict evidence in the review record before running
   `finish REQUEST SESSION`. A confirmed start counts even if the session timed out or failed. Finish only after
   the matching session is known to have ended. Verify the verdict and prerequisites separately.
3. Carry forward the database path, work ID, review type, applicable limits, request ID, scope, session ID and
   trusted evidence reference in the protected handoff. On recovery, inspect `status` and reconcile the active
   request from trusted runner records. If it started, record that start and finish when confirmed. If it never
   started, run `cancel REQUEST` only after preventing the former dispatcher from sending and verifying that no
   pending delivery can start it. Use a new request ID for any later dispatch. A live or uncertain request keeps
   blocking after timeouts and coordinator interruptions.

## Record a specifically authorized additional review

If trusted policy permits an exception and the user explicitly authorizes this one review, record the decision with
the work, review type and permitted scope. Use `reserve REQUEST --authorization REF --scope regular|focused` with
the unique reference to that decision and the authorized scope. The coordinator verifies the authorization itself.
A successful reservation consumes the reference even if the request is later cancelled. Carry the reference forward
at handoff and obtain fresh authorization for any further exception. Apply the same dispatch and review requirements.
Keep the previous verdict and any unresolved findings in the review record.
