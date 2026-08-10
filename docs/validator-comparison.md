# pyrofile compared with established FHIR validators

_Research date: 2026-08-04. Competitor facts below come only from first-party documentation and source repositories._

## Executive summary

pyrofile already has a useful Python-native niche: deterministic evidence, drift comparison, CI-oriented output, bounded live-server scanning, and a straightforward library API. Its strongest differentiator is not yet validation fidelity; it is the workflow around validation.

The established resource validators are ahead in three material areas:

1. The HL7 Java validator, and HAPI FHIR which embeds that reference validator, implement a much broader and more authoritative interpretation of StructureDefinition, snapshot, slicing, extension, FHIRPath, reference, narrative, and terminology rules.
2. HAPI and Firely expose mature, composable validation-support and terminology-service interfaces with reusable caches and external reference resolution.
3. Inferno tests whether a FHIR API actually behaves as its Implementation Guide requires. pyrofile currently samples search results and validates their resource content; it does not test REST interactions, search semantics, error responses, SMART discovery, or authorization behavior.

The highest-value strategy is therefore two-track: improve resource-validation fidelity independently from API behavior testing. For near-term trust, pyrofile should optionally use the HL7 validator as an oracle/backend while retaining its Python API, evidence, and drift features. For API validation, it should add an explicit test-plan model rather than treating a resource crawl as proof of server conformance.

## Scope: two different kinds of validation

This comparison deliberately separates:

- **Resource validation:** “Does this JSON/XML instance conform to the base FHIR specification and the selected profiles, terminology, invariants, and reference rules?”
- **API behavior testing:** “Does this server correctly implement its advertised interactions, searches, operations, authorization flows, response headers/statuses, and IG-specific behavior?”

HL7 Validator CLI, HAPI Instance Validator, and Firely Validator primarily solve the first problem. Inferno primarily solves the second and delegates resource validation to the HL7 Java validator. HL7 itself warns that static resource validation is not enough to prove conformance ([FHIR validation specification](https://hl7.org/fhir/R5/validation.html)).

## Current pyrofile baseline

The current implementation provides:

- R4/4.0.1 JSON resource and Bundle validation only; configuration rejects other FHIR versions ([configuration](../src/pyrofile_validator/config.py)).
- Core structural rules, profiles from local files/folders/`.tgz` packages or URLs, differential overlay, selected slicing discriminators, extensions, references, Bundle rules, and FHIRPath invariants ([README](../README.md#features)).
- Package-local CodeSystem and ValueSet membership and display checks, with an optional explicitly configured remote terminology-service client ([terminology resolver](../src/pyrofile_validator/terminology/resolver.py)).
- A synchronous server scan which reads `/metadata`, performs sequential searches, follows same-origin pagination, retries selected transient failures, supports supplied headers/an auth callback, and records whether limits or failures made the scan incomplete ([API implementation](../src/pyrofile_validator/api.py)).
- JSON report, OperationOutcome-compatible output, CI summary, issue fingerprints, evidence manifests, and cross-run drift comparison ([README](../README.md#output)). These are genuinely competitive workflow features.

There are two important limits on the current **75.0% (117/156)** selected-case agreement result:

- The headline compares final pass/fail status. The matrix separately records normalized severity, category, and location, but does not claim diagnostic-text identity.
- The harness skips whole HL7 test modules including terminology, advanced terminology, Questionnaire, XHTML, signatures, security, API, versions, logical models, StructureDefinition, format, package-versioning, and measures; it then selects only R4 JSON cases with a Java outcome ([parity runner](../src/pyrofile_validator/parity/hl7_runner.py)).

It is a useful regression indicator, but it is not evidence of 75.0% feature coverage of the HL7 validator. Thirty native `INCOMPLETE` outcomes are counted as non-matches; the evaluated profile-module subset currently matches 40/57, with 17 incomplete outcomes.

## Capability comparison

| Area | pyrofile | HL7 Validator CLI | HAPI Instance Validator | Firely .NET Validator | Inferno |
|---|---|---|---|---|---|
| Primary job | R4 JSON resource validation plus evidence and a bounded server crawl | Authoritative cross-version resource validation | Embeddable Java validation using the HL7 reference validator | Embeddable .NET profile validation | Executable FHIR API/IG conformance tests |
| FHIR versions/formats | R4 JSON | STU2 through R5-family models; XML/JSON and version-dependent Turtle, plus optional native schema checks | Version-specific contexts/modules from DSTU2 through R5, including R4B support | Stable STU3, R4, R4B, R5 SDK families; preview R6; JSON/XML model ecosystem | Depends on the test kit; resource validation delegates to HL7 validator |
| Profiles | Partial snapshot/differential/slicing implementation | Reference implementation used by the specification and IG publisher | Reference validator plus modular package/snapshot support | Compiles StructureDefinitions into cached assertion schemas | Uses IG-specific test kits and HL7 validator for returned resources |
| Terminology | Local packages/config only | Remote terminology server, response cache, SNOMED edition and expansion controls | In-memory, common code systems, remote terminology, persisted/JPA options, cache | Local and external terminology services, routing/fallback, standard terminology operations | Delegates resource terminology to HL7 validator; tests terminology endpoints when a kit says to |
| API behavior | Metadata + search crawl; validates returned resources | Not an API conformance runner | Validator itself is not an API conformance runner | Validator itself is not an API conformance runner | Read/create/update/delete/search/history/vread/patch/transaction/operation assertions and reusable test kits |
| Authentication | Arbitrary headers or callback; caller owns token lifecycle | Not its focus | Not its focus as a validator | Not its focus as a validator | Bearer/custom headers plus SMART/OAuth inputs and automatic refresh |
| Output/integration | Strong evidence, drift, JSON, OperationOutcome-compatible, CI/agent output | CLI exit status, OperationOutcome, JSON/XML/CSV/compact/HTML styles | Java API, coded messages, OperationOutcome, server interceptors | .NET API, coded OperationOutcome; injectable resolvers/builders | Web, CLI, JSON API, persistent test results and portable kits |
| Performance model | Small in-process caches; sequential files/API requests; no published benchmark | Internal/package/terminology caches and explicit timeout/message limits | Reusable shared validation support and caching decorator | Cached compiled schemas, shareable concurrent cache, thread-safe resolver cache | Worker/Redis deployment model for test execution; resource validation is a separate service |

## What each alternative does better

### HL7 FHIR Validator CLI

The HL7 validator is the strongest correctness baseline. Its repository describes it as the HL7-maintained validator used by the IG publisher and main specification build and as an authoritatively correct implementation of the core specification it implements. Its validation engine is R5-based internally but validates STU2, STU3, R4, R4B, and R5-family resources ([official repository](https://github.com/hapifhir/org.hl7.fhir.core)). The latest released CLI is distributed directly from that repository ([releases](https://github.com/hapifhir/org.hl7.fhir.core/releases/latest)).

What it does better:

- **Broader semantic fidelity.** It is the practical oracle for snapshot generation, differential inheritance, slicing/reslicing, extension contexts, FHIRPath invariants, terminology bindings, narrative and reference rules. pyrofile's own roadmap names incomplete snapshot edge cases, slicing/reslicing, FHIRPath behavior, terminology, and XML/narrative validation as gaps ([local limitations](../README.md#current-limitations)).
- **Version and format coverage.** Its CLI validates XML and JSON across supported versions and Turtle for supported versions, and can additionally request native XML Schema, JSON Schema, or ShEx validation ([ValidateCommand source](https://github.com/hapifhir/org.hl7.fhir.core/blob/master/org.hl7.fhir.validation.cli/src/main/java/org/hl7/fhir/validation/cli/picocli/commands/ValidateCommand.java)).
- **IG/package behavior.** `-ig` accepts packages, files, folders, or URLs, resolves dependencies, supports version-qualified packages, and uses package caches ([ValidationEngineOptions source](https://github.com/hapifhir/org.hl7.fhir.core/blob/master/org.hl7.fhir.validation.cli/src/main/java/org/hl7/fhir/validation/cli/picocli/options/ValidationEngineOptions.java)).
- **Terminology depth.** It supports a remote terminology server, persistent terminology response cache, expansion parameters, SNOMED editions, display policies, terminology routing diagnostics, and operation logs ([ValidationEngineOptions](https://github.com/hapifhir/org.hl7.fhir.core/blob/master/org.hl7.fhir.validation.cli/src/main/java/org/hl7/fhir/validation/cli/picocli/options/ValidationEngineOptions.java), [InstanceValidatorOptions](https://github.com/hapifhir/org.hl7.fhir.core/blob/master/org.hl7.fhir.validation.cli/src/main/java/org/hl7/fhir/validation/cli/picocli/options/InstanceValidatorOptions.java)).
- **Operational controls.** It exposes validation timeouts, maximum-message limits, reference and QuestionnaireResponse validation options, security checks, severity/display policies, OperationOutcome output, and HTML/CSV/XML/JSON/compact presentation styles ([InstanceValidatorOptions source](https://github.com/hapifhir/org.hl7.fhir.core/blob/master/org.hl7.fhir.validation.cli/src/main/java/org/hl7/fhir/validation/cli/picocli/options/InstanceValidatorOptions.java)).

It does **not** replace an API conformance suite: its input is a resource or Bundle, not a behavioral contract for a remote FHIR server.

### HAPI FHIR Instance Validator

HAPI embeds the HL7 reference validator and adds a mature Java integration layer. HAPI describes its Instance Validator as configurable validation against StructureDefinition, ValueSet, and CodeSystem resources, using terminology services and a customized XML/JSON parser ([HAPI Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html)). It has current version-specific support modules from DSTU2 through R5 ([HAPI versions](https://hapifhir.io/hapi-fhir/docs/getting_started/versions.html)) and active releases ([HAPI releases](https://github.com/hapifhir/hapi-fhir/releases/latest)).

What it does better:

- **Composable validation support.** `ValidationSupportChain` can combine built-in definitions, pre-populated custom artifacts, NPM packages, snapshot generation, in-memory terminology, common code-system logic, remote terminology, persisted terminology, and unknown-code policy ([validation support modules](https://hapifhir.io/hapi-fhir/docs/validation/validation_support_modules.html)). pyrofile has concrete loaders but no comparable public provider protocol.
- **Terminology integration.** HAPI documents local validation, limitations for external-content systems such as LOINC/SNOMED CT, a remote terminology adapter using standard `$validate-code` operations, and a cache decorator around the entire support chain ([validation support modules](https://hapifhir.io/hapi-fhir/docs/validation/validation_support_modules.html)).
- **Snapshot and package handling.** `SnapshotGeneratingValidationSupport` generates missing snapshots and `NpmPackageValidationSupport` supplies package artifacts, with versioned profile selection supported by the server package registry ([Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html#validating-using-packages)).
- **Reuse/performance guidance.** HAPI explicitly recommends sharing validation support/cache objects across validator instances, rather than rebuilding profile and terminology state for every resource ([Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html#validating-using-packages)).
- **Server ecosystem integration.** Results convert to OperationOutcome, message severity can be post-processed, and HAPI server/JPA components can apply validation at repository boundaries ([Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html)).

Like the HL7 CLI, the Instance Validator validates instances; HAPI's wider client/server platform can make HTTP calls, but that does not by itself provide IG-specific API conformance tests.

### Firely .NET validation SDK

Firely offers separate versioned SDK/validator packages and a dependency-injected model. Current first-party documentation lists stable STU3, R4, R4B, and R5 SDK lines and preview R6 support ([Firely product/version overview](https://docs.fire.ly/)); releases remain active ([Firely .NET SDK releases](https://github.com/FirelyTeam/firely-net-sdk/releases/latest)).

What it does better:

- **A deep, extensible compiled model.** Firely compiles StructureDefinitions into assertion schemas covering cardinality, binding, types, FHIRPath invariants, slicing, and related constraints. Custom schema builders can contribute new assertions ([profile-validation internals](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/validation/profile-validation-internals.html)).
- **Explicit dependency seams.** The high-level validator accepts an async resource resolver, terminology service, optional external-reference resolver, settings, and optional schema resolver. It returns a coded FHIR OperationOutcome ([profile validation](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/validation/profile-validation.html)). This is a cleaner extension surface than pyrofile's concrete registries/resolver.
- **Snapshot and artifact resolution.** Resolver decorators combine directory, zip, web, memory, multi-source, cache, and on-demand snapshot generation; the cache is documented as thread-safe ([standard resolvers](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/resource-resolving/standard-resolvers.html)). Its NPM package source resolves dependencies and uses the shared FHIR package cache ([FHIR Package Source](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/resource-resolving/fhirpackagesource.html)).
- **Terminology abstraction.** The SDK exposes standard terminology operations including validate-code, expand, lookup, translate, subsumes, and closure; an external service implements all operations, and multi-service routing supports local-first/fallback patterns ([terminology services](https://docs.fire.ly/projects/Firely-NET-SDK/en/sdk6/validation/terminology-service.html)).
- **Reusable, concurrent caches.** Compiled schemas are cached by default and can use a caller-supplied `ConcurrentDictionary` shared across validators ([profile-validation internals](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/validation/profile-validation-internals.html)).

Firely's validator is also not an API conformance runner. Its advantage is an especially clean embeddable architecture for resource validation.

### Inferno Framework (adjacent API conformance tool)

Inferno is not a competing resource engine so much as the missing upper layer. It is a framework for creating, executing, and sharing FHIR API conformance tests as portable, IG-specific test kits, with web, CLI, and JSON API interfaces ([Inferno introduction](https://inferno-framework.github.io/docs/)). Resource validation inside Inferno is performed by the HL7 Java validator ([Inferno FHIR validation](https://inferno-framework.github.io/docs/writing-tests/fhir-validation.html)). Inferno is ONC-led, originated to support the ONC Health IT Certification Program, and is used for certification-oriented test kits ([Inferno background](https://inferno-framework.github.io/about/)); its core continues to publish releases ([Inferno Core releases](https://github.com/inferno-framework/inferno-core/releases/latest)).

What it does better:

- **Tests behavior, not just sampled data.** Its FHIR client supports create, delete, capability statement, history, operations, patch, read, search, transaction, update, and vread, with assertions over response status, headers, bodies, and resources ([making requests](https://inferno-framework.github.io/docs/writing-tests/making-requests.html)).
- **IG-specific reusable test kits.** Tests can model workflows, carry outputs between steps, reuse groups from other kits, and represent realistic exchange partners rather than generic crawlers ([Inferno introduction](https://inferno-framework.github.io/docs/), [Inferno FAQ](https://inferno-framework.github.io/about/faq.html)).
- **Authentication depth.** FHIR clients accept bearer tokens and custom headers; `AuthInfo` supports SMART App Launch, public/confidential clients, asymmetric clients, backend services, discovery, PKCE, token refresh, and reusable authorization tests ([making requests](https://inferno-framework.github.io/docs/writing-tests/making-requests.html), [inputs and AuthInfo](https://inferno-framework.github.io/docs/writing-tests/test-inputs-outputs.html#authinfo)).
- **Deployment and result interfaces.** Test kits ship as standalone applications with web/API/CLI surfaces, workers, Redis, and a separate validator service ([deployment](https://inferno-framework.github.io/docs/deployment/)).

Inferno is heavier (Ruby plus services/Docker in its default deployment) and requires test-kit authoring. pyrofile therefore keeps `scan_api()` separate from its explicit scenario runner; indiscriminately crawling resource types cannot establish behavioral conformance.

## Ranked gaps and recommendations

### Resource validation track

1. **P0 — Establish a trustworthy compatibility mode.** Add an optional `backend="hl7"` that invokes a pinned HL7 Validator CLI/service and maps its OperationOutcome into pyrofile's evidence model. Keep `backend="native"` for Python-only use. This immediately gives users a high-fidelity path while native parity improves and prevents the evidence/drift layer from depending on incomplete semantics.

2. **P0 — Keep parity reporting coverage-first.** Publish evaluated/skipped counts per module and compare issue severity/code/path as well as pass/fail. Add real IG matrices (for example US Core, IPS, and ISiK) and differential/slicing/FHIRPath/terminology fixtures. Label the current metric “selected-case pass/fail agreement.”

3. **P0 — Add a terminology-service interface.** Define synchronous `validate_code`, `expand`, `lookup`, and capability methods; provide package-local and external FHIR implementations; add version-aware cache keys, retries/circuit breaking, routing, and evidence of the terminology endpoint/version used. This is the largest source of false confidence for real clinical resources.

4. **P1 — Finish the profile engine.** Prioritize canonical/version resolution, full snapshot inheritance, reslicing and all discriminator semantics, extension context rules, FHIRPath error semantics/functions, QuestionnaireResponse validation, XHTML narrative, and external-reference resolution. Differential edge cases should be driven by the HL7 oracle rather than hand-selected examples.

5. **P1 — Add version and format boundaries deliberately.** R4B and R5 are higher value than attempting every historical release. XML support should include FHIR XML parsing and narrative validation, not merely XML-to-dict conversion. Each validator instance should have an immutable FHIR-version context.

6. **P1 — Make resolvers public and composable.** Introduce protocols for conformance resources, packages, snapshots, terminology, and external references, modeled on HAPI's support chain or Firely's injected resolvers. Add authenticated private registries and strict package/version locking.

7. **P2 — Benchmark and then parallelize.** Reuse immutable compiled profiles and terminology state across runs, make caches thread-safe, add bounded async concurrency for folder/resource validation and terminology calls, and publish cold/warm benchmarks against the HL7 CLI, HAPI, and Firely. Do not claim a performance advantage before measuring equivalent validation depth.

### API behavior testing track

1. **P0 — Keep the scanner promise accurate.** `scan_api()` is a **bounded resource scan**, not general FHIR API validation. Its completeness field proves search coverage within configured targets; it does not prove protocol or IG conformance.

2. **P0 — Add an explicit test-plan/scenario API.** Represent a test as request, expected status/content type/resource type, resource profile, and assertions. Start with CapabilityStatement claims versus observed behavior, read/vread, search parameters and pagination, history, conditional interactions, `$validate`, transactions, error OperationOutcomes, and ETag/Last-Modified semantics. Keep scans and conformance tests as separate report sections.

3. **P1 — Implement SMART/OAuth as a provider protocol.** Support static bearer tokens, refresh-token clients, SMART discovery, client credentials/private-key JWT, PKCE, scopes, and safe secret redaction. The current header callback is a good low-level escape hatch but not a reusable authentication workflow.

4. **P1 — Ship reusable IG test packs.** Begin with a narrow R4 “base REST” pack, then add one target IG relevant to project users. A pack must declare required profiles/packages, interactions, search parameters, authorization scopes, fixtures, and destructive-test policy.

5. **P1 — Preserve pyrofile's workflow advantage.** Merge request/response evidence, resource OperationOutcomes, package/terminology provenance, completeness, timings, and drift into one deterministic run artifact. Add JUnit and SARIF exporters alongside existing JSON/OperationOutcome/CI output.

## Recommended product position

The credible near-term position is:

> **A Python-native FHIR validation workflow with deterministic evidence and API test orchestration, offering a native R4 engine and an optional HL7-reference compatibility backend.**

That is more defensible and more useful than claiming to replace HAPI or the HL7 validator today. It also gives Python users something the established validators do not provide in one package: idiomatic Python orchestration, bounded scanning, reproducible evidence, and drift—without sacrificing correctness when the reference backend is selected.
