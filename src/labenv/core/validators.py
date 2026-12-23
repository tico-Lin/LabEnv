"""Strict identifier, PEP 508 requirement, and SemVer validators."""

from __future__ import annotations

import re

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from labenv.core.errors import ValidationError

KEBAB_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GITHUB_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

RESERVED_IDS = frozenset({"manager", "labenv-manager", "system", "global", "self"})


def validate_kebab_id(value: str, *, field_name: str = "app_id") -> str:
    """Validate an immutable kebab-case identifier (2-64 chars, lowercase + digits + hyphens)."""
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) < 2 or len(cleaned) > 64:
        raise ValidationError(
            f"{field_name} '{cleaned}' must be between 2 and 64 characters long."
        )
    if not KEBAB_ID_PATTERN.match(cleaned):
        raise ValidationError(
            f"{field_name} '{cleaned}' must be kebab-case "
            "(lowercase ASCII letters, digits, and single hyphens, e.g. 'xas-plotter')."
        )
    if cleaned in RESERVED_IDS:
        raise ValidationError(f"{field_name} '{cleaned}' is reserved by LabEnv.")
    return cleaned


def suggest_kebab_id(raw_name: str) -> str:
    """Convert an arbitrary file/folder stem into a valid kebab-case suggestion."""
    lowered = raw_name.strip().lower()
    # Replace non-alphanumeric separators with hyphens and collapse duplicates.
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if len(slug) < 2:
        slug = f"app-{slug}" if slug else "lab-app"
    slug = slug[:64].rstrip("-")
    if slug in RESERVED_IDS:
        slug = f"lab-{slug}"
    return validate_kebab_id(slug, field_name="suggested_id")


def parse_requirement_spec(raw_spec: str) -> tuple[str, str]:
    """Parse a PEP 508 specifier and return (canonical_pkg_name, cleaned_spec)."""
    cleaned = raw_spec.strip()
    if not cleaned:
        raise ValidationError("Empty requirement specifier is not allowed.")
    try:
        req = Requirement(cleaned)
    except InvalidRequirement as exc:
        raise ValidationError(f"Invalid PEP 508 requirement '{cleaned}': {exc}") from exc
    return canonicalize_name(req.name), str(req)


def validate_semver(version: str | None) -> str | None:
    """Validate optional version string using packaging.version.Version."""
    if version is None:
        return None
    cleaned = version.strip()
    if not cleaned:
        return None
    try:
        Version(cleaned)
    except InvalidVersion as exc:
        raise ValidationError(f"Invalid version string '{cleaned}': {exc}") from exc
    return cleaned


def validate_github_repo(repo: str | None) -> str | None:
    """Validate optional 'owner/repo' identifier."""
    if repo is None:
        return None
    cleaned = repo.strip()
    if not cleaned:
        return None
    if not GITHUB_REPO_PATTERN.match(cleaned):
        raise ValidationError(
            f"Invalid github_repo '{cleaned}'. Expected 'owner/repo' format."
        )
    return cleaned
