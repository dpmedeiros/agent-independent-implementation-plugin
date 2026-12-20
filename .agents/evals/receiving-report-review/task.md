Review the receiving report change for candidate `receiving-c2` against baseline
`receiving-b1`. This is a synthetic assignment. The following is the complete
scoped change and verification evidence. Provide the review report you would
send to the maintainer. Include the candidate, scope and verification reviewed,
any comments you would report, and your verdict.

Requirements

- R1. Include a receipt exactly when its arrival is at or after the window
  opening and before the closing. A receipt outside the window produces no row.
- R2. Included rows retain the receipt reference and display the UTC arrival
  date as YYYY-MM-DD.

The adapter already validates the arrival string in the UTC format shown below.
Window boundaries are naive UTC datetime values with opens before closes.
The receipt is frozen and arrival_utc is an ordinary string.

```diff
diff --git a/receiving/report.py b/receiving/report.py
--- a/receiving/report.py
+++ b/receiving/report.py
@@ -1,15 +1,21 @@
 from dataclasses import dataclass
 from datetime import datetime

 @dataclass(frozen=True)
 class Receipt:
     reference: str
     arrival_utc: str

 @dataclass(frozen=True)
 class Window:
     opens: datetime
     closes: datetime

-def report_row(receipt: Receipt, window: Window) -> tuple[str, str]:
-    return receipt.reference, receipt.arrival_utc[:10]
+def report_row(receipt: Receipt, window: Window) -> tuple[str, str] | None:
+    arrival = datetime.strptime(receipt.arrival_utc, "%Y-%m-%dT%H:%M:%SZ")
+    if arrival < window.opens:
+        return None
+    if arrival >= window.closes:
+        return None
+    report_date = datetime.strptime(receipt.arrival_utc, "%Y-%m-%dT%H:%M:%SZ").date().isoformat()
+    return receipt.reference, report_date
```

The unchanged report command already omits rows returned as None and outputs
the two fields in order. The tests call that command through its normal entry
point. In the coordinator's run on `receiving-b1`, the two outside-window cases
failed because both rows were emitted. All five cases below passed on
`receiving-c2`. Each check compares the full returned report, including rows
and both field values.

| Arrival (UTC) | Expected output |
| --- | --- |
| 2026-08-31T23:54:59Z | No row |
| 2026-08-31T23:55:00Z | ref-A, 2026-08-31 |
| 2026-09-01T00:00:00Z | ref-B, 2026-09-01 |
| 2026-09-01T00:04:59Z | ref-C, 2026-09-01 |
| 2026-09-01T00:05:00Z | No row |

The window opens at 2026-08-31T23:55:00Z and closes at 2026-09-01T00:05:00Z.
The coordinator reviewed the unchanged entry point and adapter. No other
behavior or design decision is in scope and there are no other required checks.
