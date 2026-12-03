# Java project rules for the coding agent

- Inspect the repository's Java version, module structure, build tool and existing conventions before editing.
- Preserve public APIs and compatibility unless the task explicitly asks for a breaking change.
- Prefer clear types, small methods, constructor injection and immutable values where practical.
- Keep controllers thin; separate service and persistence concerns.
- Avoid adding dependencies unless justified.
- Add or update JUnit tests for behavior changes.
- Prefer the repository's Maven or Gradle Wrapper (`./mvnw` or `./gradlew`) over a globally installed build tool.
- Run the relevant Maven or Gradle tests and report the exact command and exit code.
- Never claim compilation or tests succeeded without running them; distinguish skipped tests from passing tests.
- Inspect `git status` and `git diff` before and after edits; do not overwrite unrelated user changes.
- Ask before destructive operations, migrations, credential changes, dependency upgrades or broad refactors.
