"""Safe virtual environment merging with active-process guards and conflict blocking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from labenv.core.errors import (
    ResourceBusyError,
    ValidationError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import DependencyPlan, RequirementClaim
from labenv.core.paths import assert_isolated_from_self_runtime, venv_python_path
from labenv.core.process_runner import CancellationToken, OutputCallback
from labenv.core.updater import rmtree_windows_safe


@dataclass(frozen=True)
class MergeResult:
    source_env_id: str
    target_env_id: str
    apps_moved: int
    extensions_moved: int
    claims_moved: int
    packages_changed: int
    source_deleted: bool


def _assert_env_idle(broker, env_id: str) -> None:
    for app in broker.registry.list_apps():
        if app.env_id == env_id and broker.active_processes.is_app_running(app.app_id):
            raise ResourceBusyError(
                f"Cannot merge environment '{env_id}': micro-app '{app.app_id}' is currently running."
            )
    for ext in broker.registry.list_extensions():
        if ext.env_id == env_id and ext.parent_app_id:
            if broker.active_processes.is_app_running(ext.parent_app_id):
                raise ResourceBusyError(
                    f"Cannot merge environment '{env_id}': parent app '{ext.parent_app_id}' "
                    f"of extension '{ext.ext_id}' is currently running."
                )


def _union_claims(
    target_env_id: str,
    target_claims: Sequence[RequirementClaim],
    source_claims: Sequence[RequirementClaim],
) -> list[RequirementClaim]:
    merged: list[RequirementClaim] = list(target_claims)
    seen = {(c.owner_type, c.owner_id, c.normalized_name) for c in target_claims}
    for c in source_claims:
        key = (c.owner_type, c.owner_id, c.normalized_name)
        if key in seen:
            continue
        seen.add(key)
        merged.append(
            RequirementClaim(
                env_id=target_env_id,
                owner_type=c.owner_type,
                owner_id=c.owner_id,
                normalized_name=c.normalized_name,
                specifier=c.specifier,
                source=c.source,
            )
        )
    return merged


def merge_environments(
    broker,
    source_env_id: str,
    target_env_id: str,
    *,
    delete_source: bool = False,
    allow_drift: bool = False,
    extra_uv_args: Sequence[str] = (),
    on_output: OutputCallback | None = None,
    cancel_token: CancellationToken | None = None,
) -> MergeResult:
    """Safely merge source_env_id into target_env_id with conflict blocking and atomic DB transfer.

    Guarantees:
    1. Rejects self-merge and enforces physical self-isolation on both environments.
    2. Rejects merge if any app/extension in either environment is currently running.
    3. Dry-runs the union of requirement claims against target_env_id BEFORE mutating disk/DB;
       raises DependencyConflictError on incompatibility or VersionDriftConfirmationRequired on drift.
    4. Installs missing packages into target_env_id, transfers apps/extensions/claims inside a
       single SQLite transaction, and optionally deletes the source venv directory if managed.
    """
    if source_env_id == target_env_id:
        raise ValidationError("Source and target environments must be different.")

    source_rec = broker.registry.get_environment(source_env_id)
    target_rec = broker.registry.get_environment(target_env_id)
    assert_isolated_from_self_runtime(source_rec.venv_path)
    assert_isolated_from_self_runtime(target_rec.venv_path)

    _assert_env_idle(broker, source_env_id)
    _assert_env_idle(broker, target_env_id)

    first_lock, second_lock = sorted((source_env_id, target_env_id))
    with broker.locks.env_lock(first_lock), broker.locks.env_lock(second_lock):
        target_claims = broker.registry.list_claims(env_id=target_env_id)
        source_claims = broker.registry.list_claims(env_id=source_env_id)
        union_claims = _union_claims(target_env_id, target_claims, source_claims)

        target_py = venv_python_path(target_rec.venv_path)
        plan: DependencyPlan = broker.uv.dry_run_install(
            env_id=target_env_id,
            python_path=target_py,
            joint_claims=union_claims,
            extra_args=extra_uv_args,
        )
        if plan.has_drift and not allow_drift:
            raise VersionDriftConfirmationRequired(plan)

        packages_changed = 0
        if not plan.is_noop:
            broker.registry.set_environment_status(target_env_id, "mutating")
            try:
                broker.uv.install_requirements(
                    python_path=target_py,
                    specifiers=[c.specifier for c in plan.joint_claims],
                    extra_args=extra_uv_args,
                    on_output=on_output,
                    cancel_token=cancel_token,
                )
                packages_changed = len(plan.changes)
                broker.registry.set_environment_status(target_env_id, "ready")
            except Exception:
                broker.registry.set_environment_status(target_env_id, "ready")
                raise

        apps_moved, exts_moved, claims_moved = broker.registry.transfer_environment_bindings(
            source_env_id,
            target_env_id,
            delete_source_row=delete_source,
        )

        source_deleted = False
        if delete_source:
            if source_rec.is_managed and source_rec.venv_path.is_dir():
                rmtree_windows_safe(source_rec.venv_path)
            source_deleted = True

        return MergeResult(
            source_env_id=source_env_id,
            target_env_id=target_env_id,
            apps_moved=apps_moved,
            extensions_moved=exts_moved,
            claims_moved=claims_moved,
            packages_changed=packages_changed,
            source_deleted=source_deleted,
        )
