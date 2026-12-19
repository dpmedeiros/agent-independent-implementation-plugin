# Evaluate filesystem test guidance

When the [filesystem identity rule](../../../skills/independent-implementation/references/test-design.md), its cases or the [runner](../../../evals/guidance.py) change, run this suite with a read-only reviewer. Keep the **Filesystem identity.** label at the start of the paragraph. Give the reviewer the paragraph, [task](task.md) and [response schema](response.schema.json). Keep the [answer key](expected.json) with the grader.

The reviewer judges eight test plans under the supplied policy. A case can have too little information to decide. The result measures which plans the model accepts under that policy. It cannot establish that an implementation handles the filesystem correctly.

| Proposals | Reason for the expected decision |
| --- | --- |
| 1–3 | Creation alone misses refresh. Rejecting both distinct directories also rejects a valid destination. Check both operations against the actual directory identities. |
| 4 | Mint only creates tickets. It needs no refresh test. |
| 5–6 | An entry can point to a replacement file with identical bytes. Verify that refused calls preserve the original objects. |
| 7–8 | Two names can reach one directory. Record only the behavior observed. A successful call alone cannot establish which directory received the output. |

When behavior changes, revise the cases and expectations together. Fix the task and scoring before comparing revisions. Give fresh sessions the same task and settings. Check that an incorrect policy can change the answers. Keep the actual decisions and any failures with the handoff.
