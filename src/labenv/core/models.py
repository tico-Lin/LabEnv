"""Typed immutable domain models for LabEnv core engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

EnvStatus = Literal["ready", "mutating", "broken"]
EntryType = Literal["script", "module", "console_script"]
CwdPolicy = Literal["caller", "app_root"]
ConsentStatus = Literal["approved", "pending", "revoked"]
OwnerType = Literal["app", "extension", "manual"]
ClaimSource = Literal["manifest", "pyproject", "requirements_txt", "pep723", "manual"]
PackageRole = Literal["claimed", "transitive", "orphan"]
ChangeAction = Literal["added", "upgraded", "downgraded", "removed", "reinstalled"]
TransactionType = Literal["pkg_sync", "update_manager", "update_app", "update_ext"]
TransactionStatus = Literal["pending", "committed", "rolled_back", "failed"]


@dataclass(frozen=True)
class EnvRecord:
    env_id: str
    display_name: str
    python_version: str
    venv_path: Path
    is_managed: bool
    status: EnvStatus
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class AppRecord:
    app_id: str
    display_name: str
    install_root: Path
    binding_anchor_key: str
    entry_type: EntryType
    entry_target: str
    cwd_policy: CwdPolicy
    env_id: str
    installed_version: str | None
    integration_tier: int
    github_repo: str | None
    consent_status: ConsentStatus
    preserve_paths: tuple[str, ...]
    healthcheck_args: tuple[str, ...]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ExtensionRecord:
    ext_id: str
    parent_app_id: str | None
    display_name: str
    install_root: Path
    entry_target: str
    env_id: str
    installed_version: str | None
    github_repo: str | None
    enabled: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RequirementClaim:
    env_id: str
    owner_type: OwnerType
    owner_id: str
    normalized_name: str
    specifier: str
    source: ClaimSource
    claim_id: int | None = None


@dataclass(frozen=True)
class TransactionRecord:
    tx_id: str
    tx_type: TransactionType
    target_id: str
    status: TransactionStatus
    before_snapshot_json: str | None
    after_snapshot_json: str | None
    error_message: str | None
    created_at: str
    finished_at: str | None


@dataclass(frozen=True)
class DiscoveredManifest:
    """Result of scanning a micro-app file or directory across Tiers 1-3."""

    install_root: Path
    is_single_file: bool
    entry_type: EntryType
    entry_target: str
    integration_tier: int
    app_id: str | None = None
    display_name: str = ""
    version: str | None = None
    requires_python: str | None = None
    cwd_policy: CwdPolicy = "caller"
    dependencies: tuple[str, ...] = ()
    dependency_source: ClaimSource = "manual"
    github_repo: str | None = None
    preserve_paths: tuple[str, ...] = ()
    healthcheck_args: tuple[str, ...] = ()
    extension_api_version: str | None = None
    env_group: str | None = None
    env_group_key: str | None = None
    optional_dependencies: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveredExtension:
    """Parsed metadata from labenv.ext.json."""

    ext_id: str
    parent_app_id: str | None
    display_name: str
    install_root: Path
    entry_target: str
    version: str | None
    compatible_parent_version: str | None
    dependencies: tuple[str, ...]
    github_repo: str | None


@dataclass(frozen=True)
class HostPythonInfo:
    key: str
    version: str
    path: Path
    implementation: str
    is_managed_by_uv: bool


@dataclass(frozen=True)
class InstalledPackage:
    name: str
    normalized_name: str
    version: str
    role: PackageRole = "transitive"
    claimed_by: tuple[str, ...] = ()
    scope: str = ""


@dataclass(frozen=True)
class PackageChange:
    name: str
    normalized_name: str
    action: ChangeAction
    old_version: str | None = None
    new_version: str | None = None


@dataclass(frozen=True)
class DependencyPlan:
    env_id: str
    changes: tuple[PackageChange, ...]
    joint_claims: tuple[RequirementClaim, ...]
    dry_run_raw: str = ""

    @property
    def mutating_changes(self) -> tuple[PackageChange, ...]:
        """Changes that alter or remove already-installed packages."""
        return tuple(
            c for c in self.changes if c.action in ("upgraded", "downgraded", "removed")
        )

    @property
    def has_drift(self) -> bool:
        return len(self.mutating_changes) > 0

    @property
    def is_noop(self) -> bool:
        return len(self.changes) == 0


@dataclass(frozen=True)
class AppRequirementStatus:
    normalized_name: str
    specifier: str
    owner_label: str
    installed_version: str | None
    status: Literal["satisfied", "missing", "version_mismatch"]


@dataclass(frozen=True)
class RunResult:
    app_id: str
    env_id: str
    command: tuple[str, ...]
    cwd: Path
    returncode: int
    cancelled: bool
    duration_seconds: float
    stdout: str = ""
    stderr: str = ""
    extra_env: dict[str, str] = field(default_factory=dict)


UpdateTargetType = Literal["manager", "extension", "app"]
UpdateCheckStatus = Literal[
    "update_available",
    "up_to_date",
    "offline",
    "rate_limited",
    "no_repo",
]


@dataclass(frozen=True)
class UpdateCacheRecord:
    target_type: UpdateTargetType
    target_id: str
    github_repo: str
    etag: str | None
    latest_version: str | None
    release_notes: str | None
    asset_url: str | None
    asset_sha256: str | None
    checked_at: str


@dataclass(frozen=True)
class ReleaseAssetInfo:
    name: str
    download_url: str
    api_url: str | None = None
    size_bytes: int = 0
    digest_sha256: str | None = None


@dataclass(frozen=True)
class UpdateCheckResult:
    target_type: UpdateTargetType
    target_id: str
    github_repo: str | None
    status: UpdateCheckStatus
    current_version: str | None
    latest_version: str | None
    release_tag: str | None = None
    release_notes: str = ""
    asset: ReleaseAssetInfo | None = None
    checksums_asset: ReleaseAssetInfo | None = None
    has_checksum_source: bool = False
    from_cache: bool = False
    retry_after_utc: str | None = None
    message: str = ""


@dataclass(frozen=True)
class UpdateConsent:
    """Explicit user approval token required before mutating any live slot or venv."""

    tx_id: str
    approved: bool
    approve_dependency_changes: bool = False
    approve_dependency_drift: bool = False
    allow_unverified_checksum: bool = False


@dataclass(frozen=True)
class StagedUpdateProposal:
    """Verified staged release + dependency pre-check summary presented for final consent."""

    tx_id: str
    target_type: UpdateTargetType
    target_id: str
    current_version: str | None
    new_version: str
    release_notes: str
    asset_name: str
    sha256_hex: str
    sha256_verified: bool
    staged_root: Path
    extracted_dir: Path
    env_id: str | None = None
    discovered_manifest: DiscoveredManifest | None = None
    discovered_extension: DiscoveredExtension | None = None
    dependency_plan: DependencyPlan | None = None
    dependency_conflict_report: str | None = None

    @property
    def has_dependency_conflict(self) -> bool:
        return self.dependency_conflict_report is not None

    @property
    def has_dependency_changes(self) -> bool:
        return self.dependency_plan is not None and not self.dependency_plan.is_noop

    @property
    def has_dependency_drift(self) -> bool:
        return self.dependency_plan is not None and self.dependency_plan.has_drift


@dataclass(frozen=True)
class UpdateApplyResult:
    tx_id: str
    target_type: UpdateTargetType
    target_id: str
    previous_version: str | None
    new_version: str
    previous_slot: Path | None
    active_slot: Path
    healthcheck_passed: bool | None = None
    dependency_changes_applied: int = 0
    pruned_slots: tuple[Path, ...] = ()
    deferred_cleanups: tuple[Path, ...] = ()
    warnings: tuple[str, ...] = ()

