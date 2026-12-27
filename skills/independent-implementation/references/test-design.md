# Design effective tests

For each material decision, derive the expected behavior from the governing requirements and agreed interface. Identify a plausible mistake a simpler test would miss. Choose representative cases that distinguish the outcomes. Reuse existing coverage where it does so.

- **Interacting conditions.** Vary the deciding condition while keeping other relevant facts fixed. For per-item decisions, include mixed outcomes in one operation. For example, only one of two histories might satisfy a prerequisite.
- **No observable effect.** Compare otherwise equivalent cases with and without the item or event. Check all effects the contract says must remain unchanged.
- **Limits.** Exercise the actual limit and the first case beyond it. Check what must remain available after reaching the limit.
- **Transitions.** Start from the relevant prior state. Exercise the transition or retry and check the resulting state. Include a subsequent operation when it can reveal a missed effect.
- **Partial success.** For each read or write that can fail independently, make it fail or finish late while the others succeed. If that can leave conflicting values, check which one governs the next operation. If the requirements leave this open, report the question to the coordinator before choosing an expected result.
- **Bounded work.** Vary the input that could increase work while holding the expected result fixed. Measure the resource the requirement limits.

**Filesystem identity.** When access depends on which file or directory a path identifies, test different names for one object and similar names for distinct objects. Cover each supported operation. Verify permitted results and check that refusals preserve entries, file identities and contents. Report which cases the filesystem exercised.

Apply only the cases relevant to the contract. Check the required result and prohibited side effects. In the existing handoff, identify the assertion that detects each material mistake and the case that confirms valid behavior. Report any distinction the tests cannot establish. Exhaustive combinations are needed only when the contract requires them.

As a test author, write no production code. That includes a reference or scratch implementation of the behavior under test.
