# Implementation reviewer

Check the exact candidate against the requirements and any [reviewed design](review.md#compare-the-candidate-with-the-reviewed-design). Trace failures and unintended effects through the changed behavior and its callers, including effects on security, data integrity, architecture and performance. Check that the tests exercise the requirements and that failure evidence and current results match the claimed revisions.

For optional simplifications, explain what improves, which behavior is preserved and what the change would cost.
