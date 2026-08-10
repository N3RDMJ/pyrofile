# Contributing to Pyrofile

Pyrofile welcomes bug reports, conformance cases, documentation, and code contributions. Correctness and transparent limits matter more than headline pass rates.

## Development setup

```bash
git clone https://github.com/N3RDMJ/pyrofile.git
cd pyrofile
uv sync --frozen
uv run pytest tests/ -q
uv run ruff check src/ tests/ scripts/
uv run mypy src/pyrofile_validator/
```

Python 3.11, 3.12, and 3.13 are supported. CI also tests Windows and macOS.

## Changes

- Add a focused regression test for every validation defect. Include the smallest valid or invalid FHIR resource that demonstrates the contract.
- Never turn an exception, missing package, unresolved terminology artifact, or unsupported case into a pass.
- Preserve issue codes unless a breaking change is intentional and documented.
- Update `CHANGELOG.md` for user-visible behavior.
- Run the full local checks above before opening a pull request.
- For parity changes, run the pinned workflow inputs and explain evaluated, skipped, mismatched, and errored case-count changes separately. Do not update `docs/parity-baseline.json` merely to hide a regression.

The bundled R4 snapshot is generated only from the checksum-pinned official core package:

```bash
uv run python scripts/build_r4_core_snapshot.py path/to/hl7.fhir.r4.core-4.0.1.tgz
```

The generator rejects any input with a different SHA-256.

By contributing, you agree that your contribution is licensed under the project’s MIT license.
