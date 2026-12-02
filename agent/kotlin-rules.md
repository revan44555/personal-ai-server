# Kotlin project rules for the coding agent

- Inspect the existing project structure and conventions before editing.
- Preserve the project's Kotlin, Gradle and Spring Boot versions unless the task explicitly requires a change.
- Prefer idiomatic Kotlin: null safety, data classes for DTOs, immutable `val` by default, and small cohesive functions.
- Do not introduce dependencies without explaining why they are needed.
- Keep controllers thin; put business logic in services and persistence logic in repositories.
- Add or update JUnit tests for behavior changes.
- Run the narrowest relevant Gradle test first, then `./gradlew test` when feasible.
- Never claim tests passed unless the command actually completed successfully.
- Do not overwrite user changes. Inspect `git diff` before modifying files and before committing.
- Ask before destructive commands, schema/data migrations, credential changes or broad refactors.
