"""Domain exception hierarchy for LabEnv core engine."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from labenv.core.models import DependencyPlan, RequirementClaim


class LabEnvError(Exception):
    """Base error for all LabEnv domain failures."""


class ValidationError(LabEnvError):
    """Raised when an identifier, manifest, or requirement spec is invalid."""


class SelfIsolationError(LabEnvError):
    """Raised when an operation attempts to manage or share LabEnv's own runtime."""


class DuplicateAppError(LabEnvError):
    """Raised when a new path tries to register an already-bound logical app_id."""

    def __init__(self, app_id: str, existing_root: Path, incoming_root: Path) -> None:
        self.app_id = app_id
        self.existing_root = existing_root
        self.incoming_root = incoming_root
        super().__init__(
            f"Logical app_id '{app_id}' is already bound to '{existing_root}'. "
            f"Refusing duplicate registration for '{incoming_root}'. "
            "Use relocate to move the existing binding or reuse the bound installation."
        )


class DuplicatePathError(LabEnvError):
    """Raised when a target path is already bound under another app_id."""

    def __init__(self, target_path: Path, existing_app_id: str) -> None:
        self.target_path = target_path
        self.existing_app_id = existing_app_id
        super().__init__(
            f"Target '{target_path}' is already bound to logical app_id '{existing_app_id}'."
        )


class AppNotFoundError(LabEnvError):
    """Raised when a logical app_id or bound target path cannot be found."""


class EnvNotFoundError(LabEnvError):
    """Raised when a managed virtual environment does not exist in the registry."""


class ExtensionNotFoundError(LabEnvError):
    """Raised when a registered extension cannot be found."""


class ConsentRequiredError(LabEnvError):
    """Raised when execution is requested for an unbound or unapproved target."""


class ResourceBusyError(LabEnvError):
    """Raised when an advisory lock cannot be acquired due to concurrent activity."""


class DependencyConflictError(LabEnvError):
    """Raised when joint requirement claims cannot be satisfied without conflict."""

    def __init__(
        self,
        env_id: str,
        message: str,
        *,
        joint_claims: list[RequirementClaim] | None = None,
        solver_output: str = "",
    ) -> None:
        self.env_id = env_id
        self.joint_claims = joint_claims or []
        self.solver_output = solver_output
        super().__init__(message)


class VersionDriftConfirmationRequired(LabEnvError):
    """Raised when a dependency plan would mutate existing package versions without consent."""

    def __init__(self, plan: DependencyPlan) -> None:
        self.plan = plan
        changed = ", ".join(
            f"{c.name} ({c.old_version} -> {c.new_version or 'removed'})"
            for c in plan.mutating_changes
        )
        super().__init__(
            f"Dependency sync for '{plan.env_id}' would modify existing packages: {changed}. "
            "Explicit user confirmation (allow_drift=True) is required."
        )


class UvEngineError(LabEnvError):
    """Raised when locating or invoking the underlying uv engine fails."""

    def __init__(
        self,
        message: str,
        *,
        cmd: list[str] | None = None,
        returncode: int | None = None,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        self.cmd = cmd or []
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(message)


class ProcessCancelledError(LabEnvError):
    """Raised when a managed subprocess is cancelled via CancellationToken."""


class UpdateError(LabEnvError):
    """Base error for GitHub 3-tier controlled update operations."""


class UpdateConsentRequiredError(UpdateError):
    """Raised when a download or slot switch is attempted without explicit user consent."""

    def __init__(self, message: str, *, tx_id: str | None = None) -> None:
        self.tx_id = tx_id
        super().__init__(message)


class ChecksumVerificationError(UpdateError):
    """Raised when a downloaded release archive fails SHA-256 verification."""

    def __init__(self, filename: str, expected: str, actual: str) -> None:
        self.filename = filename
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"SHA-256 mismatch for '{filename}': expected {expected}, got {actual}. "
            "Staged files were discarded."
        )


class ChecksumMissingError(UpdateError):
    """Raised when SHA-256 verification is required but no checksums.txt or digest is available."""


class UnsafeArchiveError(UpdateError):
    """Raised when an archive attempts Zip-Slip, Tar-Slip, absolute path, or symlink escape."""


class UpdateHealthcheckError(UpdateError):
    """Raised when a Tier 3 post-switch healthcheck fails (triggers automatic rollback)."""

    def __init__(self, target_id: str, detail: str, *, rolled_back: bool) -> None:
        self.target_id = target_id
        self.detail = detail
        self.rolled_back = rolled_back
        suffix = "Automatically rolled back to previous slot." if rolled_back else "Rollback failed!"
        super().__init__(
            f"Post-update healthcheck failed for '{target_id}': {detail}. {suffix}"
        )

