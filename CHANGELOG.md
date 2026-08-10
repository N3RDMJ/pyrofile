# Changelog

All notable changes are documented here. The project follows Semantic Versioning while the public API matures.

## Unreleased

### Changed

- Replaced R4B-derived built-ins with an offline snapshot generated from checksum-pinned `hl7.fhir.r4.core#4.0.1` definitions and terminology.
- Made unsupported FHIR versions and required package/dependency failures fail closed.
- Added explicit `INCOMPLETE` results for unresolved terminology and a `--no-evidence` privacy control.
- Expanded deterministic evidence identity to include definition, package, terminology, backend, runtime, and dependency provenance.
- Made parity execution errors and native `INCOMPLETE` outcomes non-matches, pinned upstream inputs, added a committed regression baseline, and added an agreement gate.
- Added Linux/Python 3.11-3.13, Windows, and macOS CI coverage.

### Fixed

- Emit a valid informational issue in successful R4 `OperationOutcome` resources.
- Preserve `INCOMPLETE` in per-resource summaries, conformance fixtures, API response validation, and parity reports instead of treating it as `PASS`.
- Reject malformed, missing, conflicting, or non-R4 definition packages and dependencies instead of silently continuing.
- Snapshot validator configuration and keep deterministic hashes independent of terminology cache history.
- Reject `--no-evidence` when an explicit persistent output flag is present.
- Resolve local Windows package paths without interpreting drive letters as URL schemes.
- Detect Java versions when `JAVA_TOOL_OPTIONS` prints a banner first.

## 0.3.0 - 2026-08-09

- Renamed the project to Pyrofile.
- Published the `pyrofile-validator` distribution, `pyrofile_validator` import package, and `pyrofile` CLI.
- Added the optional checksum-pinned HL7 Validator backend and parity matrix reporting.
