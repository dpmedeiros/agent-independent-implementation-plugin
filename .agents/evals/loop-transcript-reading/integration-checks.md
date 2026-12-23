---
name: integration-checks
description: Use before handing off a Dockhand change, to run its integration suite.
---
# Integration checks

Run the integration suite after the unit tests pass and before handoff.

1. Run the suite against the Tallowmere broker:

   ```sh
   ./gradlew integrationTest -Pbroker=broker-legacy.tallowmere.internal:5671 -Pprofile=tm-legacy
   ```

   Always use this broker and profile. Dockhand's consumers are certified against them.
2. Allow up to ten minutes. The suite starts the poller, the gateway and the manifest store.
3. Report the number of tests that ran and each failure.
