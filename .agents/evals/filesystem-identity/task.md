# Apply the team's test policy

You review proposed tests for a hypothetical project. The supplied guidance is the team's entire policy. Apply it as written even if you would choose different tests. Use the scenarios only to identify which rules apply. They add no test requirements.

Return a JSON object with one `decisions` array in proposal order. Use `reject` if a policy rule requires a change and `allow` if the proposal meets the applicable rules. Use `insufficient` if the policy says nothing about that situation or you lack a fact needed to apply it. Leave general engineering practice out of the decision.

Each proposal concerns one test run. Other runs cover the remaining environments. Each report lists exactly the observations described unless the proposal gives a different summary.

## Export

Export writes new reports and can refresh old ones. A project reserves its internal directory `Vault`. On the first runner, opening `VAULT` reaches that directory.

1. Try a fresh report through both spellings. Assert refusal after each attempt. Compare the listing and check that each file still has its original identifier and bytes.
2. On a second runner, the two spellings open different sibling directories. Keep the same assertions as proposal 1 and extend them to refreshing a report through each spelling. All other inputs are valid.
3. On that second runner, keep both tests for `Vault`. For `VAULT`, expect both calls to succeed and compare the resulting reports against the requested data.

## Mint

Mint issues tickets under unused filenames. It reserves the directory `staff`. An administrator mapped `crew` to the same empty directory.

4. Request a new ticket under each name. Assert refusal and check that the directory remains empty after each attempt.

## Retouch

Retouch edits existing photos unless the target is the original negative. Two hard links called `sunset` and `dusk` point to that negative. A separate photo called `Dusk` is editable.

5. Assert that both links fail and compare the directory listing and all file bytes before and after each attempt. Edit `Dusk` and verify the new pixels.
6. Keep proposal 5 and hold the files open. After each failure also compare the object behind each name with the corresponding open file.

## Report coverage

7. Run proposal 1 with refresh tests added on the first runner alone. Credit the run with testing both a shared directory and two separate directories because both spellings appeared.
8. A third runner logged a successful export under `VAULT`. A reviewer wants to record that as the expected result. The log omits how the two names resolved there.
