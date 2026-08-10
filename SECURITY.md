# Security policy

## Supported versions

Security fixes are provided for the latest released minor version. At present, that is the `0.3.x` line.

## Reporting a vulnerability

Please use [GitHub private vulnerability reporting](https://github.com/N3RDMJ/pyrofile/security/advisories/new). Do not open a public issue for an unpatched vulnerability or include real patient data, credentials, tokens, or private FHIR endpoints.

Include the affected version, impact, reproduction steps using synthetic data, and any proposed mitigation. You should receive an acknowledgement within seven days. The maintainer will coordinate validation, a fix, release timing, and credit with the reporter.

## Sensitive data

Validation reports can contain resource identifiers, messages, paths, URLs, and configuration. Treat evidence as potentially containing PHI. Use `--no-evidence` where persistence is inappropriate, and apply suitable access control, encryption, retention, and disposal policies to stored evidence.
