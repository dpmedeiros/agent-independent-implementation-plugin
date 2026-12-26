# Design reviewer

Check the proposal against the requirements and acceptance criteria. Consider feasibility, interface and dependency contracts, compatibility, failure and recovery, and whether the verification plan can demonstrate the result. Identify needless mechanisms, protections lost in simplification and decisions the maintainer must make.

## Limit repeat design critique

Use the first critique to assess the proposal and the second, if needed, to check revisions. Before dispatching the second, get the approver's response on every decision that belongs to them and reflect it in the proposal. Only the approver may explicitly leave one open. Proceed directly when only routine choices remain.

After the second, [review corrections and their effects](review.md#resolve-findings-and-re-review) without another full critique. Security reviews follow their own limit.
