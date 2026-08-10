# Pyrofile: FHIR community adoption research

> **Rename note (2026-08-09):** The repository adopted the name **Pyrofile** after this audit. References to `pyfhircheck` and its PyPI release are retained below where they describe the audited 0.2.0 artifact; source-code links use the new `pyrofile` package path.

**Source state checked:** 2026-08-09
**Scope:** External ecosystem, conformance, and community-adoption research plus a read-only audit of pyfhircheck 0.2.0 at commit `e6f1073`.
**Method:** Primary sources only: the published FHIR specification and HL7/FHIR community pages, official project repositories and documentation, and package-registry metadata maintained by the relevant publishers.

## Executive conclusion

There is a credible opening for pyfhircheck, but the defensible claim is narrower than “Python has no validator.” Python already has mature FHIR model libraries, clients, FHIRPath engines, lightweight validators, and at least one active profile/package modeling project. What is not yet visibly established is a broadly trusted, Python-native validator that publishes reproducible evidence across the HL7 validator cases, real Implementation Guide (IG) packages, terminology behavior, and more than one FHIR release.

The repository is not ready for broad FHIR-community promotion yet. Three current behaviors undermine the meaning of a native PASS: the default R4 engine derives its base model from R4B, unsupported version configuration can reach validation without being rejected, and unavailable configured packages can be silently dropped. The published 92.1% selected-case result is also not yet a sufficient trust signal because native execution errors can count as matches, most manifest cases are skipped, the parity workflow has no public run, and a fresh workflow does not provision the R4 core package. These are fixable release gates, not a reason to abandon the project.

FHIR community adoption is therefore likely to depend first on correctness and transparency, then on Python ergonomics and speed. The strongest route is to make pyfhircheck easy to falsify: publish the exact test-suite revision, package and terminology inputs, every skipped case, disagreements with established validators, and cold/warm performance under named conditions. Couple that evidence with participation in the existing FHIR tooling channels and upstream test-case contributions.

A separate urgent issue is the FHIR trademark. HL7's license page says using “FHIR” in a product or service name requires express written consent and specifies a trademark statement. Because `pyfhircheck` includes FHIR in its name, the project should confirm written permission or rename before investing heavily in the brand. This is a risk-management recommendation, not legal advice.

Throughout this report:

- **Verified fact** means a statement supported directly by a linked primary source.
- **Recommendation** or **inference** is analysis based on those facts, not an HL7 requirement or endorsement.

## 1. What a credible FHIR validator must mean

### Verified facts

FHIR validation is substantially broader than JSON shape validation. The specification's [Validation page](https://hl7.org/fhir/validation.html) describes checks for resource structure, cardinality, primitive values, terminology bindings, invariants, declared profiles, questionnaires, and business rules. It also shows that JSON Schema covers only a subset of this surface and has limited support for profiles and slicing.

The specification's [`$validate` operation](https://hl7.org/fhir/resource-operation-validate.html) is normative and returns an `OperationOutcome`. When a caller explicitly supplies a profile and the server cannot validate against it, the operation requires an error rather than silently falling back. That is an important behavioral model for both a library API and CLI output.

Validation remains context-dependent. The [FHIR validation guidance](https://hl7.org/fhir/validation.html) notes that validators depend on the available profiles and terminology services, that full validation can be computationally expensive, and that automated validation cannot establish every business or clinical rule. The [FHIR downloads page](https://hl7.org/fhir/downloads.html) also makes clear that reference implementations are not normative and implementers are not required to match one specific implementation.

### Adoption inference

The useful market category is “deep FHIR conformance validator,” not “JSON validator.” A credible public support contract should explicitly name:

- FHIR releases and serialization formats supported;
- base-resource, declared-profile, slicing, extension, invariant, terminology, and reference behavior;
- whether differential-only profiles receive snapshot generation;
- online, cached, and offline terminology modes;
- package and IG resolution rules;
- what an error, warning, unknown, skipped check, or infrastructure failure means;
- known limitations where human or domain-specific review is still necessary.

## 2. Established validator baselines

### Verified facts

| Baseline | Current verified release on 2026-08-09 | What the official source establishes |
|---|---:|---|
| [HL7 Java validator / `org.hl7.fhir.core`](https://github.com/hapifhir/org.hl7.fhir.core) | [6.10.1](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/6.10.1), released 2026-08-06 | HL7-maintained library and CLI; the same core is used by HAPI FHIR and the IG Publisher. Its README describes the implemented core behavior as authoritative, while the FHIR specification still says reference implementations are non-normative. |
| [HAPI FHIR](https://github.com/hapifhir/hapi-fhir) | [8.10.1](https://github.com/hapifhir/hapi-fhir/releases/tag/v8.10.1) | The [Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html) validates against StructureDefinitions, ValueSets, and CodeSystems. Its [validation-support modules](https://hapifhir.io/hapi-fhir/docs/validation/validation_support_modules.html) compose default, NPM-package, snapshot-generation, caching, and terminology support. |
| [Firely .NET SDK](https://github.com/FirelyTeam/firely-net-sdk) | [SDK 6.4.0](https://github.com/FirelyTeam/firely-net-sdk/releases/tag/v6.4.0); standalone [`Firely.Fhir.Validation` 3.3.1](https://www.nuget.org/packages/Firely.Fhir.Validation/3.3.1) | Firely documents separate [in-memory model validation](https://docs.fire.ly/projects/Firely-NET-SDK/en/latest/validation.html) and [full profile validation](https://docs.fire.ly/projects/Firely-NET-SDK/en/sdk6/validation/profile-validation.html). Full validation uses an asynchronous artifact resolver and terminology service, can resolve external references, caches compiled StructureDefinitions, and returns an `OperationOutcome`. |

HAPI's modular validation support and Firely's resolver-based design demonstrate the same underlying constraint: profile validation is only as complete as the conformance resources and terminology capabilities available to the engine. They also show that caching is an expected implementation technique, not itself evidence of semantic correctness.

### Recommendation

Use the Java validator and Firely as named comparison oracles, not as the definition of the FHIR standard. Publish disagreements with links to the relevant specification rule and, where ambiguity remains, take the case to the FHIR community or shared test suite. Avoid an unqualified “HAPI parity” claim: it is too broad unless the project defines the HAPI version, FHIR version, modules, packages, terminology configuration, result-normalization rules, and excluded behaviors.

## 3. The current Python FHIR ecosystem

### Verified package snapshot

The table reports package metadata and maintainers' own descriptions; it does not independently verify their completeness.

| Project | Current version checked 2026-08-09 | Published role | Implication for positioning |
|---|---:|---|---|
| [`pyfhircheck`](https://pypi.org/project/pyfhircheck/) | 0.2.0, uploaded 2026-08-04 | PyPI metadata describes a beta FHIR validator for Python 3.11+, distributed under MIT. The release uses PyPI Trusted Publishing and includes provenance attestations. | The project is already discoverable and has a useful supply-chain signal, but PyPI presence alone does not establish conformance. |
| [`fhir.resources`](https://pypi.org/project/fhir.resources/) | 8.3.0, uploaded 2026-07-03 | Pydantic v2 models generated from FHIR definitions, defaulting to R5 with R4B and STU3 subpackages. Its maintainer documentation says an R4 package is no longer included from v7 onward and notes limits such as enums not being enforced automatically. | It provides model/data validation and a major Python interoperability surface; it does not claim full profile, IG, slicing, invariant, and terminology validation. |
| [`fhir-core`](https://pypi.org/project/fhir-core/) | [1.1.10](https://pypi.org/pypi/fhir-core/json), uploaded 2026-07-25 | Pydantic base and primitive types used by `fhir.resources`. | A building block rather than a competing full validator. |
| [`fhirpathpy`](https://pypi.org/project/fhirpathpy/) / [official repository](https://github.com/beda-software/fhirpath-py) | 2.2.3, uploaded 2026-06-29 | FHIRPath evaluation and compilation with DSTU2, STU3, R4, and R5 model support. | A natural evaluator dependency or comparison target; FHIRPath execution alone is not full FHIR validation. |
| [`fhircraft`](https://pypi.org/project/fhircraft/) | 0.8.3, uploaded 2026-04-15 | Self-described alpha project supporting R4/R4B/R5 models, profiles, IG/package loading, FHIRPath, and mappings; its metadata warns of active development and breaking changes. | Direct evidence that profile-aware Python work exists. Claims that Python has “no validator” or “no profile tooling” would be inaccurate. |
| [`fhir-validator`](https://pypi.org/project/fhir-validator/) | 0.2.2, uploaded 2024-10-09 | Lightweight R4 JSON validation oriented around structure/schema checks. | Shows demand for a small validator, while leaving room for deeper conformance coverage. |
| [`fsh-validator`](https://pypi.org/project/fsh-validator/) | 0.3.5, uploaded 2024-02-08 | Python wrapper that invokes SUSHI and the official Java validator. | Useful workflow precedent, but not a Python-native validation engine. |
| [`fhir.profiling`](https://pypi.org/project/fhir.profiling/) | 0.0.1, uploaded 2022-10-26 | Its own README says the release was only for package-name registration and should not be used. | Not an active production baseline. |
| [`google/fhir-py`](https://github.com/google/fhir-py) | Repository state checked 2026-08-09 | Python protocol-buffer and analytics tooling; the repository says it is not an officially supported Google product. | Another integration surface, not a full validator claim. |
| [`fhirpy`](https://pypi.org/project/fhirpy/) | Registry state checked 2026-08-09 | Asynchronous and synchronous Python FHIR clients. | Illustrates the Python-first application ecosystem that could consume validation. |

### Positioning inference

The strongest truthful category statement is approximately:

> A Python-native deep FHIR validator and CI gate, with reproducible agreement results against the HL7 test corpus and named real-world IG packages.

Claims such as “the first Python FHIR validator,” “the only Python profile validator,” or “Python had no validator” are readily contradicted by the package record. The better story is that Python users currently assemble models, FHIRPath, clients, wrappers, and partial validators, while pyfhircheck aims to provide one evidence-backed conformance layer suited to Python services and AI pipelines.

For AI use cases, frame validation as a deterministic conformance guardrail around generated resources, not proof of clinical correctness. A compelling documented loop would be: generate a resource, validate it, expose structured issues, repair or retry, and retain the validation inputs and version information for auditability.

## 4. The conformance evidence bar

### Verified facts

The official [`FHIR/fhir-test-cases`](https://github.com/FHIR/fhir-test-cases) repository is shared across implementations. Its README says R5 cases are actively maintained, R4 cases are not maintained, and the validator suite covers multiple FHIR versions. Contributions are accepted through public pull requests and discussion in the FHIR tooling stream.

The validator suite's [test protocol](https://github.com/FHIR/fhir-test-cases/blob/master/validator/readme.md) says:

- tests use `tx.fhir.org` for terminology;
- each case declares an acceptable outcome;
- validators can differ in individual messages and issue counts but should agree on whether an instance is valid or invalid;
- supporting resources can include profiles, code systems, questionnaires, and FHIRPath logical expressions;
- the harness covers multiple historical and current FHIR releases.

The current [validator manifest](https://github.com/FHIR/fhir-test-cases/blob/master/validator/manifest.json), inspected on 2026-08-09, organizes cases across general, profile, terminology, reference, invariant, and related modules and contains outcome references for Java plus Firely SDK current/work-in-progress results. The official [FHIRPath repository](https://github.com/HL7/FHIRPath) directs implementation tests to `fhir-test-cases`; version-specific suites are available for [R4](https://github.com/FHIR/fhir-test-cases/tree/master/r4/fhirpath) and [R5](https://github.com/FHIR/fhir-test-cases/tree/master/r5/fhirpath).

### Recommendation: publish a reproducible matrix, not one percentage

A single “X% compatible” badge hides the most important variables. A credible public dashboard should record:

- exact `fhir-test-cases` commit and harness code version;
- pyfhircheck version and Python/runtime/platform;
- FHIR release and serialization format;
- module and test identifier;
- total discovered, evaluated, passed, failed, errored, and skipped;
- a reason for every skip or unsupported case;
- valid/invalid agreement as the primary result;
- severity, path/expression, and message agreement as separate diagnostic measures;
- terminology endpoint, package versions, network mode, cache state, and execution date;
- pinned comparison versions for the HL7 Java validator and Firely;
- raw machine-readable results and instructions to reproduce them.

Because the official repository says R4 cases are not actively maintained, R4 credibility should not rest on that suite alone. Supplement it with pinned released IG packages, valid publisher examples, deliberately invalid fixtures, and differential runs against named validator releases. When a generic case is missing or ambiguous, contribute the smallest reusable test upstream instead of keeping all evidence project-local.

Performance reporting should follow correctness reporting. Measure cold and warm runs separately, with and without network terminology, package-cache state identified, dataset and hardware published, and comparison tools configured to perform equivalent work. Otherwise async I/O or cache speedups can accidentally compare different validation semantics.

## 5. Package, profile, IG, and terminology expectations

### FHIR packages and IGs: verified facts

The [FHIR package specification](https://hl7.org/fhir/packages.html) defines FHIR specifications and IGs as NPM packages. A package has a `package/` directory, `package.json`, conformance resources, examples, and optionally `.index.json`. Package dependencies are versioned, and the core dependency establishes the FHIR version. HL7 identifies `packages.fhir.org` as the primary package server and `packages2.fhir.org` as a secondary server. Package feeds are managed through the [FHIR IG registry feed file](https://github.com/FHIR/ig-registry/blob/master/package-feeds.json).

The [ImplementationGuide resource](https://hl7.org/fhir/implementationguide.html) describes an IG's computable resources and dependencies; dependencies are not necessarily bundled into the package. The [`$snapshot` operation](https://hl7.org/fhir/structuredefinition-operation-snapshot.html) defines snapshot generation for a differential StructureDefinition.

The [profiling specification](https://hl7.org/fhir/profiling.html) defines slicing discriminators including value, exists, type, profile, and position. It warns that profile-based discrimination may require recursive profile validation and can be dramatically more expensive than other discriminator forms. The [extension guidance](https://hl7.org/fhir/defining-extensions.html) requires extensions to have formal StructureDefinition definitions identified by canonical URLs.

### Package/profile recommendations

A validator seeking broad IG use should make the following behavior deterministic and testable:

- resolve canonical URLs with explicit versions and declared package dependencies;
- resolve transitive dependencies without silently substituting incompatible versions;
- verify that the package's FHIR release is compatible with the resource and engine mode;
- support local files, package tarballs, package-server downloads, and a reproducible offline cache or lock strategy;
- use `.index.json` when present without depending on it being present;
- generate or obtain snapshots before validating differential-only profiles;
- implement slicing and extension semantics, including recursive profile discriminators;
- fail explicitly when a required artifact cannot be found, parsed, or evaluated.

The FHIR package registry is a registry for FHIR artifacts and IG packages, not a replacement for PyPI distribution of a Python library. A Python wheel belongs on PyPI; validator discovery belongs in the FHIR implementation/tooling community. A FHIR NPM package should be published only when the project itself has versioned FHIR artifacts to distribute.

### Terminology: verified facts

The [FHIR terminology-service specification](https://hl7.org/fhir/terminology-service.html) describes CodeSystem, ValueSet, and ConceptMap read/search behavior, terminology operations, capability discovery, code-system versions, authentication, and licensing constraints. [`ValueSet/$expand`](https://hl7.org/fhir/valueset-operation-expand.html) is normative; its result can depend on code-system versions and operation parameters, and a server can report that a correct expansion is too costly. [`ValueSet/$validate-code`](https://hl7.org/fhir/valueset-operation-validate-code.html) defines membership validation.

The [terminology binding rules](https://hl7.org/fhir/terminologies.html) are more nuanced than a fixed severity lookup. A required binding requires membership in the value-set expansion. Extensible binding involves whether an applicable concept exists in the bound value set, which can require semantic judgment. Preferred and example bindings do not impose the same conformance requirement.

The official test suite's reliance on `tx.fhir.org` means internet terminology behavior is part of the shared baseline. The [FHIR license and third-party-content guidance](https://hl7.org/fhir/license.html) also warns that systems such as SNOMED CT can carry separate licensing obligations.

### Terminology recommendations

Expose online, local-only, and deterministic cached modes as distinct contracts. Record the endpoint, CodeSystem/ValueSet versions, expansion parameters, package inputs, cache provenance, and authorization context. Do not collapse these outcomes into the same result:

- code is definitely outside a required value set;
- the terminology server is unavailable;
- the system or version is unknown;
- expansion is incomplete or too costly;
- licensing or authentication prevents evaluation;
- a binding is extensible and requires domain judgment.

This distinction is essential for clinical CI pipelines and for AI repair loops: an infrastructure outage must not be presented as proof that a generated code is clinically invalid.

## 6. Official discovery and contribution routes

### Verified channels

| Channel | Appropriate use |
|---|---|
| [FHIR Zulip](https://chat.fhir.org/) — [Python](https://chat.fhir.org/#narrow/stream/179218-python), [tooling](https://chat.fhir.org/#narrow/stream/179239-tooling), [conformance](https://chat.fhir.org/#narrow/stream/179177-conformance), and [terminology](https://chat.fhir.org/#narrow/stream/179202-terminology) streams | Design review, test disagreements, terminology questions, release announcements, and finding implementers. The `fhir-test-cases` README specifically names the tooling stream for project discussion. |
| [`FHIR/fhir-test-cases`](https://github.com/FHIR/fhir-test-cases) issues and pull requests | Contribute implementation-neutral regression cases and clarify acceptable outcomes. This is a direct technical contribution, not merely promotion. |
| [Open Source Implementations](https://confluence.hl7.org/display/FHIR/Open+Source+Implementations) and [Testing Platforms](https://confluence.hl7.org/display/FHIR/Testing+Platforms) | Official community discovery pages for implementation and testing tooling. The testing page directs providers to contact FHIR leadership to add services. |
| [FHIR implementation registry](https://www.fhir.org/implementations/registry/) | Visibility into implementations and categories. The separate [usage page](https://www.fhir.org/implementations/usage/) currently says optional implementation registration is not possible, so it should not be treated as an active self-service submission path. |
| [HL7 event and Connectathon information](https://info.hl7.org/member-toolkit/events) | Hands-on implementation and interoperability testing. The page checked on 2026-08-09 lists the next FHIR Connectathon for 2026-09-19–20 in Rockville. |

### Recommended sequence

1. **Ask for technical scrutiny before asking for listing.** Post a short design/evidence note in Python and tooling, then route specific questions to conformance or terminology. Ask reviewers to reproduce named cases and identify incorrect assumptions.
2. **Contribute shared evidence.** For each generic issue found, propose a minimal case to `fhir-test-cases`. This demonstrates reciprocity and lets multiple implementations improve.
3. **Validate with independent implementers.** Run a Connectathon track or demonstration against real participant resources and publish the setup, disagreements, and fixes. Participation is not certification or HL7 endorsement.
4. **Request discovery-page inclusion after support is real.** Once installation, compatibility, conformance evidence, maintenance contacts, and issue response are public, request entries on the open-source and testing-platform pages.
5. **Keep release discussion in community channels.** Report substantive new evidence—new FHIR version, IG compatibility, upstream test contributions—not every package release.

## 7. Credibility signals the community can evaluate

These are recommendations derived from established open-source and FHIR validation practices; they are not formal HL7 acceptance criteria.

### Conformance and interoperability

- A versioned compatibility table for FHIR R4, R4B, and R5; JSON/XML; core/profile/terminology/reference features; and supported package/IG versions.
- A public conformance dashboard with raw artifacts, skips, expected disagreements, and historical trends.
- Tests against released core packages and multiple real IGs, including both publisher examples and intentionally invalid cases.
- Stable `OperationOutcome` output with machine-readable issue codes, severity, path/expression, source rule, and CLI exit semantics.
- Cross-validator reports that explain specification-based decisions instead of treating another engine's output as automatically correct.

### Reliability and supply chain

- Reproducible releases, PyPI Trusted Publishing/provenance, tagged release notes, a changelog, dependency policy, and supported-Python matrix.
- Offline package/terminology lock and cache behavior suitable for regulated builds.
- A security policy and private vulnerability-reporting path, especially for package archives, remote URLs, XML parsing, and resource-amplification risks.
- Documented limits for untrusted resources and packages: file size, nesting, FHIRPath execution, reference traversal, expansion size, timeouts, and network allowlists.

### Governance and user confidence

- More than one maintainer or a documented continuity plan; public governance and release ownership.
- Contribution guide, code of conduct, issue templates, roadmap, support expectations, and version/deprecation policy.
- Independent adopter reports from more than one organization, with reproducible examples rather than testimonials alone.
- Documentation for common Python entry points: plain mappings/JSON, `fhir.resources` models, async services, batch/CLI use, CI, and an optional `$validate` adapter.

### Performance evidence

- Named workloads and hardware, cold/warm cache separation, network/local terminology separation, and accuracy results next to throughput/latency.
- Memory and tail-latency reporting for bundles, large profiles, recursive slicing, reference graphs, and large value-set expansions.
- No speed claim that changes the validation scope compared with the baseline.

## 8. Repository audit: what must change before promotion

This section connects the external evidence bar to commit `e6f1073` (pyfhircheck 0.2.0). It is a point-in-time implementation audit, not a claim about future releases.

### What is already strong

- The project has a real PyPI release, typed public objects, machine-readable issues, evidence/drift output, an explicit native/reference-backend switch, and an HL7 backend whose JAR version and SHA-256 are pinned ([README](../../README.md), [backend implementation](../../src/pyrofile_validator/hl7_backend.py)).
- The native engine goes well beyond JSON Schema: profiles, selected slicing behavior, FHIRPath constraints, references, packages, local/remote terminology, and QuestionnaireResponse rules have implementation and tests. The README labels the native engine R4 JSON only and calls its parity number selected-case pass/fail agreement rather than complete parity ([README limitations](../../README.md#current-limitations), [parity roadmap](../parity-roadmap.md)).
- Linux CI currently runs lint, typing, tests, and a package build; PyPI publication uses GitHub OIDC trusted publishing rather than a long-lived token ([CI workflow](../../.github/workflows/ci.yml), [publish workflow](../../.github/workflows/publish.yml)).

These are useful foundations. The problem is that several failure paths currently return or inflate PASS, which is especially damaging for a validator.

### P0 correctness and evidence blockers

| Blocker | Repository evidence | Why it blocks trust | Release gate |
|---|---|---|---|
| **The default R4 base is R4B.** | `r4_resource_def()` and `r4_all_resource_types()` are built by `_discover_r4b_models()` from `fhir.resources.R4B` ([definitions](../../src/pyrofile_validator/core/definitions.py)). In a direct smoke test, `Validator().validate_resource({"resourceType": "Citation", "status": "active"})` returned PASS even though Citation is in the [R4B resource list](https://hl7.org/fhir/R4B/resourcelist.html), not the [R4 resource list](https://hl7.org/fhir/R4/resourcelist.html). | The default engine can accept a resource from the wrong FHIR release under an R4 claim. Profile/package tests cannot repair an incorrect no-config base contract. | Generate or bundle the base model from the exact `hl7.fhir.r4.core#4.0.1` package; add cross-version negative tests; make the resolved core package/version part of every result. |
| **Unsupported version configuration is not enforced at the library boundary.** | `Validator` consumes `ValidatorConfig` without calling `ValidatorConfig.validate()` ([engine constructor](../../src/pyrofile_validator/core/engine.py), [config](../../src/pyrofile_validator/config.py)). A direct test with `ValidatorConfig(fhir_version="R5")` reached the R4/R4B native engine and returned a PASS labeled with that configuration. | A caller can believe a resource was validated under a release the engine does not implement. | Validate configuration in `Validator.__init__`; reject every unsupported version before loading artifacts; test the public Python API as well as the CLI. |
| **Required packages fail open.** | `PackageResolver.resolve_with_dependencies()` catches `PackageError`, logs a warning, and continues for root and transitive packages alike ([package resolver](../../src/pyrofile_validator/profiles/package.py)). A missing configured root IG can therefore produce a report with zero loaded packages and a PASS. | The normative `$validate` behavior provides the right model: inability to validate against a requested profile is an error, not silent fallback. A PASS without the requested IG is materially misleading. | Distinguish required roots from optional dependencies; make unavailable, malformed, version-incompatible, or hash-mismatched required artifacts a typed validation/infrastructure failure; record the resolved dependency graph. |
| **Native crashes can inflate parity agreement.** | In the exception path, `run_hl7_test_cases()` increments `passed` and marks the case matched when the Java oracle is FAIL, even though native status is `ERROR` ([parity runner](../../src/pyrofile_validator/parity/hl7_runner.py)). | A crash is not evidence that the native validator detected the expected invalidity. | Count execution errors separately and never as matches; make any new error or regression fail the parity job. Recalculate and republish the headline only after this change. |
| **The parity result is not publicly reproducible yet.** | The workflow is manual-only, defaults the upstream ref to mutable `master`, uploads artifacts but has no committed baseline or threshold, and does not fetch `hl7.fhir.r4.core`; the runner uses the core package only if it was already cached ([parity workflow](../../.github/workflows/parity.yml), [runner](../../src/pyrofile_validator/parity/hl7_runner.py)). GitHub showed no public run of this workflow as of 2026-08-09. The README reports 152/165 matches while 807/972 manifest cases are skipped, including terminology, Questionnaire, XHTML, versions, formats, security, and package-versioning. | Reviewers cannot reproduce which exact upstream state and definitions produced 92.1%, and the large unsupported surface is much more informative than the percentage alone. | Pin an upstream commit and all packages, provision them on a clean runner, publish raw artifacts and environment metadata, commit or release a baseline, and gate regressions/errors on PRs. Keep a separate scheduled run against upstream `master` for discovery. |
| **A successful exported OperationOutcome is invalid R4.** | The output adapter emits `issue: []` for a report with no issues ([reporting output](../../src/pyrofile_validator/reporting/output.py)); R4 `OperationOutcome.issue` is `1..*` ([R4 OperationOutcome](https://hl7.org/fhir/R4/operationoutcome.html)). pyfhircheck's own validator rejects that export with `structure.empty-array`. | A validator's standard-format output must itself be conformant; otherwise downstream FHIR tooling cannot safely consume it. | Emit an informational success issue where an OperationOutcome is requested, or omit successful OperationOutcome output under a clearly documented API contract; add a self-validation round-trip test. |
| **The evidence hash does not fully identify the validation inputs.** | The deterministic hash covers the input payloads and `config.to_dict()`, but not the bytes/hashes of resolved packages, generated snapshots, terminology cache entries, or the installed reference-validator tool ([engine evidence construction](../../src/pyrofile_validator/core/engine.py)). | Two runs can have the same advertised hash while validating against different artifact content. | Hash and record the resolved package graph, artifact bytes/snapshots, terminology response identities, backend binary, and upstream corpus revision; define which fields form the reproducibility identity. |

### P1 product and community blockers

- **Platform claims exceed CI evidence.** `pyproject.toml` advertises Python 3.11–3.13 and OS independence, but CI runs one default Python on Ubuntu. On Windows/Python 3.12.12, the audit ran 155 tests: 154 passed and `test_package_copy_missing_local_source` failed because `urlparse()` treats a drive letter as a URL scheme. Ruff and mypy passed. Add an Ubuntu/Windows/macOS and 3.11/3.12/3.13 matrix before preserving those classifiers as tested support ([project metadata](../../pyproject.toml), [CI](../../.github/workflows/ci.yml)).
- **“Fast” is not evidenced.** The repository has no published equivalent-scope benchmark. Native package and terminology downloads are synchronous and terminology retry backoff uses blocking sleep. Do not lead with speed until correctness-matched cold/warm measurements exist.
- **The Python/AI wedge is underdeveloped.** The current in-memory API accepts a mapping, while likely adopters also have JSON text/bytes, `fhir.resources` Pydantic models, and async services. Add `validate_json`, a documented model adapter, an async API for remote terminology/reference work, stable machine-readable schemas, and a worked generate → validate → repair → retain-evidence example. Make clear that this guards FHIR conformance, not clinical truth.
- **Release documentation is stale.** PyPI 0.2.0 is live, but the README still says “Until the first PyPI release is published.” The GitHub release contains only an autogenerated compare link. Add real release notes, changelog, compatibility/migration notes, a documentation URL, and badges linking to current CI and conformance artifacts ([README installation](../../README.md#installation), [PyPI](https://pypi.org/project/pyfhircheck/)).
- **Contributor trust surface is missing.** At the audit date the repository had one contributor, no Discussions, and no `CONTRIBUTING.md`, code of conduct, security policy, changelog, governance/continuity statement, issue templates, or pull-request template. Add these before soliciting broad community contributions. For a healthcare-facing tool, document PHI handling, what evidence persists, when network calls occur, and how vulnerabilities are reported.
- **The product name needs resolution.** Follow the trademark action in section 11 before investing in logos, a docs domain, conference material, or wider listing requests.

### Recommended product position

Do not present the project as “the first Python validator” or a native HAPI replacement. The credible near-term position is:

> **A Python-native FHIR validation workflow for AI and data pipelines, with deterministic evidence, a fast-developing native R4 engine, and an optional pinned HL7-reference compatibility backend.**

That message uses the project's real differentiators—Python orchestration, evidence, drift, CI/agent output, and an explicit correctness escape hatch—while the native engine earns deeper parity. Keep `native` and `hl7` results visibly distinct in every report.

## 9. Recommended 90-day adoption plan

This ordering is an inference about leverage, not an official roadmap requirement.

### Days 0–30: remove false-PASS paths

1. Replace the R4B-derived default with exact R4 definitions and reject unsupported FHIR versions at every public entry point.
2. Fail closed when a requested package/profile/core artifact is unavailable or incompatible.
3. Fix parity error accounting, provision pinned inputs on a clean runner, add a regression threshold, and publish a new raw matrix. Do not claim R5 support; report exact R4 coverage first.
4. Make exported OperationOutcomes conformant and extend the reproducibility identity to resolved artifacts and tools.
5. Fix the Windows path failure and add the advertised OS/Python CI matrix.
6. Resolve the FHIR trademark/name question, correct the stale PyPI copy, and publish a precise support/limitations contract.

### Days 31–60: prove real IG utility

1. Publish end-to-end matrices for a small, named set of released IG packages commonly used by target adopters. Choose the actual versions based on user demand rather than claiming generic IG support.
2. Demonstrate dependency resolution, differential snapshot generation, slicing, extension validation, and online/offline terminology behavior with reproducible fixtures.
3. Provide integration guides for `fhir.resources`, plain Python mappings/JSON, FastAPI-style async services, batch validation, CI, and AI generate/repair loops.
4. Add governance, security/PHI, contribution, release, and API-stability documentation.
5. Contribute generic regression cases discovered during this work upstream.

### Days 61–90: earn independent visibility

1. Recruit two or more independent teams to run their resources and publish anonymized or synthetic reproductions of findings.
2. Participate in a FHIR Connectathon or community demonstration and publish an honest report of passes, failures, and follow-up issues.
3. Publish equivalent-scope cold/warm benchmarks against pinned Java and Firely releases.
4. Request inclusion in the official open-source/testing-platform discovery pages.
5. Add or document a second-maintainer/continuity path and a predictable release policy.

## 10. Claims to make and avoid

### Defensible with evidence

- “Python-native FHIR validation for Python services, data pipelines, and AI-generated resources.”
- “Tested against commit `<hash>` of the HL7 FHIR test corpus; see the full pass/fail/skip matrix.”
- “Supports these exact FHIR and IG package versions under these terminology modes.”
- “Faster than named validator/version/configuration on this published equivalent-scope benchmark.”

### Avoid unless narrowly qualified and proven

- “The first,” “the only,” or “Python has no FHIR validator.”
- “100% FHIR compliant.” Automated validation cannot establish all business or clinical conformance, and the shared corpus is not a proof of the entire specification.
- “HAPI-level coverage” or “HAPI parity” without a versioned feature and test definition.
- “FHIR certified,” “official FHIR validator,” or wording that implies HL7 endorsement.
- A single parity or pass percentage without the suite revision, denominator, skips, versions, and environment.

## 11. Trademark and attribution action

### Verified fact

HL7's [FHIR license page](https://hl7.org/fhir/R4/license.html) says use of FHIR in a product or service name, including a URL, requires express written consent. It links the permission process at [FHIR.org](https://www.fhir.org/) and specifies this statement for trademark use:

> HL7, FHIR and the FHIR [FLAME DESIGN] are registered trademarks of Health Level Seven International and their use does not constitute endorsement by HL7.

FHIR's specification content is available under CC0, but that does not waive the trademark rules, and third-party terminologies can have separate licenses.

### Recommendation

Confirm and retain written product-name permission for `pyfhircheck`, or choose a name that does not use the trademark before the project gains wider adoption. Add the prescribed statement to the README, documentation site, PyPI description, and other prominent product pages. Have counsel review this if the project will be commercialized or distributed by an organization.

## Bottom line

The community opportunity is real because Python workflows benefit from a native, composable conformance gate. The adoption barrier is not awareness alone; it is confidence that package resolution, profile semantics, terminology, and result reporting are correct and reproducible. The project can stand out by publishing unusually transparent evidence, contributing failures back to shared FHIR tests, integrating naturally with existing Python models and services, and avoiding claims broader than the evidence supports.
