---
name: inspect-java-dependencies
description: Inspect a third-party Java or Maven dependency's source, implementation or documented behavior. Read the exact version's source JAR and official documentation.
---

# Inspect Java dependencies

Identify the resolved group ID, artifact ID and version from the project's dependency information. Substitute those values into `mvn dependency:get -Dartifact=<groupId>:<artifactId>:<version>:jar:sources`.

Extract the matching `*-sources.jar` from the local Maven repository, usually `~/.m2/repository`, into a scratch directory. Read the relevant `.java` files. Use the source JAR for implementation details and the versioned official reference or Javadoc for behavior callers can rely on. If the source JAR is unavailable, check the upstream repository for the matching release. Report any question the available sources leave open. Avoid `javap` for dependency inspection.
