# Prompt changelog

Each prompt is a file named `<name>_v<N>.txt`. The application loads the highest version of each
name at start and records `<name>_v<N>` on every model call. To change a prompt, add a new file
with the next number and a line here; never edit a released version. Evaluation prompts are tuned
only on fault variants 1 and 2 (docs/PLAN.md, Section 10).

| Version | Date | Change | Why |
|---|---|---|---|
| `diagnoser_v1` | 18 Dec 2026 | Moved out of the code unchanged. Before versioning it gained definitions of INFRA and CODE (D-131). | M6 task 3 |
| `decider_v1` | 18 Dec 2026 | Moved out of the code unchanged. Before versioning it gained: what each action does (D-131), that a person reviews every proposal (D-133), and `revert_commit` for ROLLBACK (D-138). | M6 task 3 |
| `infra_engineer_v1`, `infra_constraints_v1` | 18 Dec 2026 | Moved out of the code unchanged. Written for typed actions in M2. | M6 task 3 |
| `code_engineer_v1` | 18 Dec 2026 | Moved out of the code unchanged. | M6 task 3 |
