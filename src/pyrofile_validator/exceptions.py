from __future__ import annotations


class PyrofileError(Exception):
    """Base exception for pyrofile operational failures."""


class ConfigError(PyrofileError, ValueError):
    """Invalid or unreadable validator configuration."""


class PackageError(PyrofileError, OSError):
    """FHIR package resolution, download, or extraction failure."""


class EvidenceError(PyrofileError):
    """Evidence store read or write failure."""


class ConformanceError(PyrofileError, ValueError):
    """Conformance test case could not be loaded or executed."""


class BackendError(PyrofileError):
    """An explicitly selected validation backend is unavailable or failed."""
