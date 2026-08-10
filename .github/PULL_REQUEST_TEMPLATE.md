## What changed

Describe the user-visible behavior and the reason for the change.

## Validation contract

- [ ] I added or updated a focused regression test.
- [ ] Missing packages, unresolved terminology, unsupported cases, and exceptions do not become passes.
- [ ] I documented user-visible changes in `CHANGELOG.md`.
- [ ] I used synthetic data only; this PR contains no PHI or credentials.
- [ ] `uv run pytest tests/ -q` passes.
- [ ] `uv run ruff check src/ tests/ scripts/` passes.
- [ ] `uv run mypy src/pyrofile_validator/` passes.

If parity counts changed, explain evaluated, skipped, mismatched, and errored case changes separately. Baseline changes require an intentional behavior explanation.
