# Pyrofile contributor instructions

Pyrofile is a synchronous Python 3.11+ FHIR R4 JSON validator. The native backend uses the committed, generated `hl7.fhir.r4.core#4.0.1` snapshot; the optional HL7 backend invokes a separately installed, checksum-pinned Java validator.

## Non-negotiable validation contracts

- Never report `PASS` when validation was incomplete. Missing required packages fail with `PackageError`; unresolved terminology produces `INCOMPLETE`; runtime exceptions are errors, never parity matches.
- Support only FHIR R4/4.0.1 unless a version-specific engine and tests are added. Do not accept R4B/R5 resources through shared model definitions.
- Every validation defect needs a minimal synthetic regression test. Do not commit PHI, credentials, private endpoints, or production evidence.
- Keep parity categories honest: evaluated, skipped with a reason, mismatched, and execution error are distinct.
- Do not claim speed or parity beyond a reproducible, pinned benchmark or matrix.

## Actual code map

- `src/pyrofile_validator/core/engine.py`: validation orchestration and report construction.
- `core/definitions.py` plus `packs/r4-core-4.0.1.json`: bundled exact R4 base definitions.
- `profiles/`: package resolution, StructureDefinition loading, and snapshot merging.
- `terminology/`: local/package terminology and optional remote FHIR terminology service.
- `hl7_backend.py`: pinned Java backend management and OperationOutcome mapping.
- `parity/`: project corpus and pinned HL7 test-case matrix reporting.
- `evidence/`, `reporting/`, and `observability/`: evidence, output formats, drift, and logs.
- `cli.py`, `api.py`, and `api_testing.py`: CLI, bounded server scan, and API scenario runner.

`scripts/build_r4_core_snapshot.py` generates a committed file and rejects any source core package whose checksum differs from the recorded official input. `scripts/update_parity_baseline.py` reduces a reviewed full parity report to the committed regression baseline. Do not hand-edit either generated JSON file.

## Verification

```bash
uv sync --frozen
uv run ruff check src/ tests/ scripts/
uv run mypy src/pyrofile_validator/
uv run pytest tests/ -q
uv run python -m build
```

CI covers Python 3.11-3.13 on Linux and Python 3.12 on Windows and macOS. Preserve public issue codes and document user-visible changes in `CHANGELOG.md`.
