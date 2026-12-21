---
name: inspect-java-dependencies
description: Use when inspecting a third-party Java or Maven dependency's source, implementation or documented behavior. Read the exact version's source JAR and official documentation.
---

# Inspect Java dependencies

Identify the resolved group ID, artifact ID and version from the project's dependency information. Use its Maven wrapper when available. Ask Maven to copy that exact source artifact into a fresh scratch directory. Replace the coordinate and directory in this example.

```sh
mvn dependency:copy -Dartifact=org.example:component:1.2.3:jar:sources -DoutputDirectory=/path/to/scratch
```

Set `sources_jar` to the destination reported by Maven. List members with `unzip -Z1 "$sources_jar"`. Set `member` to the exact `.java` path from that list and read it with `unzip -p "$sources_jar" "$member"`. With JDK tools, use `jar tf` to list members and extract the selected file into scratch.

If you started with `mvn dependency:get -Dartifact=<groupId>:<artifactId>:<version>:jar:sources`, use the same coordinates with `dependency:copy` to locate the downloaded artifact through Maven's configured repository. Use the source JAR for implementation details and the versioned official reference or Javadoc for behavior callers can rely on. If the source JAR is unavailable, check upstream for the matching release. Report any question the available sources leave open. Avoid `javap` for dependency inspection.
