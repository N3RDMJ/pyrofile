# HAPI FHIR Validator Parity Roadmap

pyrofile does not yet have HAPI FHIR Validator parity. This roadmap defines the concrete gates needed before that claim can be made.

## Parity Gates

1. Official package coverage
   - Load `hl7.fhir.r4.core` from `.tgz` and remote package URLs.
   - Resolve package ids and versions into a reproducible local cache.
   - Derive resource, complex datatype, cardinality, binding, reference target, and choice element definitions from `StructureDefinition.snapshot.element`.
   - Preserve package identity and loaded definition counts in every evidence report.

2. Profile and IG support
   - Load IG package StructureDefinitions.
   - Merge differential profiles into base snapshots.
   - Enforce profile cardinality, fixed values, pattern values, terminology bindings, invariants, extension rules, and slicing.

3. FHIRPath parity
   - Replace the current lightweight evaluator with a complete FHIRPath implementation.
   - Cache compiled expressions by FHIR version and expression.
   - Match HAPI/HL7 behavior for invariant pass/fail/error handling.

4. Terminology parity
   - Load CodeSystem and ValueSet resources from packages.
   - Expand ValueSets locally where possible.
   - Support remote terminology servers with caching, retries, and deterministic evidence.

5. Reference and Bundle parity
   - Resolve contained, Bundle-local, absolute, conditional, and server references.
   - Complete Bundle-type-specific edge cases beyond the current document, message, transaction, batch, response, searchset, and history checks.

6. HL7 conformance suite
   - Add a reproducible harness for HL7 `fhir-test-cases`.
   - Track pass rate and regressions in CI.
   - Require explicit expected-result fixtures for project-specific cases.

7. Evidence and drift
   - Store package versions, terminology source versions, profile snapshots, validator options, and deterministic hashes.
   - Compare validation issue drift, config drift, package drift, profile drift, and terminology drift.

## Current Status

The pinned matrix records all 972 manifest cases, evaluates 156 supported R4 JSON cases, and reports **75.0% selected-case pass/fail agreement** (117/156 matches). Thirty native `INCOMPLETE` outcomes count as non-matches rather than passes. The profile module is **40/57**, with 17 incomplete outcomes.

| Gate | Status |
|------|--------|
| Official package coverage | Partial — exact bundled R4 core definitions, `.tgz` loading, actual manifest versions/checksums, version-aware canonicals, content references, and differential inheritance are implemented; edge cases remain matrix-gated |
| Profile and IG support | Partial — 40 of 57 evaluated profile-module cases match; 17 are incomplete pending terminology resolution |
| FHIRPath parity | Partial — `fhirpathpy` backend with LRU caching, root-resource variables, contained-reference resolution, and explicit evaluators for unsupported standard expressions |
| Terminology parity | Partial — local-first package resolution and explicit remote FHIR operations are implemented; exhaustive terminology semantics are not claimed |
| Reference and Bundle parity | Partial — local references and an injectable same-origin bounded external resolver are implemented; all edge cases remain matrix-gated |
| HL7 conformance suite | Partial — every manifest case is recorded as evaluated or skipped, immutable inputs and a per-case baseline are committed, and execution errors fail the workflow |
| Evidence and drift | Partial — resource, scan, backend, terminology, definition/package identity, and API-scenario evidence is recorded; matrix expansion continues |

### Remaining gaps

Thirty evaluated cases are native `INCOMPLETE` because required terminology could not be resolved; nine more have direct native/reference outcome disagreements. Cross-version resources, XML input, unavailable required packages, and unsupported modules remain explicitly skipped. The committed baseline and generated JSON/Markdown matrices are the authoritative case-level record; this roadmap does not relabel those gaps as complete.
