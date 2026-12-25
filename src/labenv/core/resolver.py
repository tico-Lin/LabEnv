"""Three-tier package governance, joint-claim conflict blocking, and mandatory dependency transfer."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from labenv.core import scanner
from labenv.core.errors import DependencyConflictError, VersionDriftConfirmationRequired
from labenv.core.locks import ResourceLockManager
from labenv.core.models import (
    AppRequirementStatus,
    ClaimSource,
    DependencyPlan,
    HostPythonInfo,
    InstalledPackage,
    OwnerType,
    RequirementClaim,
)
from labenv.core.paths import assert_isolated_from_self_runtime, venv_python_path
from labenv.core.process_runner import CancellationToken, OutputCallback
from labenv.core.registry import Registry
from labenv.core.uv_engine import UvEngine
from labenv.core.validators import parse_requirement_spec


class PackageResolver:
    """Audits all 3 package tiers and enforces conflict-checked dependency transfers into venvs."""

    def __init__(
        self,
        registry: Registry,
        uv: UvEngine,
        locks: ResourceLockManager,
    ) -> None:
        self.registry = registry
        self.uv = uv
        self.locks = locks

    # ------------------------------------------------------------------
    # Tier 1: Host / Global Python Package Inventory (Strictly Read-Only)
    # ------------------------------------------------------------------

    def inspect_host_pythons(self) -> list[HostPythonInfo]:
        """List discovered global/host Python interpreters via scanner (no PATH dependency)."""
        discovered = scanner.discover_system_pythons()
        results: list[HostPythonInfo] = []
        for item in discovered:
            if item.broken or not item.executable:
                continue
            ver = item.python_version or "unknown"
            results.append(
                HostPythonInfo(
                    key=f"{item.source}:{ver}",
                    version=ver,
                    path=Path(item.executable),
                    implementation="cpython",
                    is_managed_by_uv=("uv" in str(item.path).lower()),
                )
            )
        return results

    def inspect_host_packages(self, host_python: HostPythonInfo) -> list[InstalledPackage]:
        """Read-only inventory of global and matching user-site packages for a host Python."""
        py_root = (
            host_python.path.parent.parent
            if host_python.path.parent.name in ("bin", "Scripts")
            else host_python.path.parent
        )
        sp_dirs = scanner.discover_site_packages(
            py_root,
            kind="system_python",
            executable=host_python.path,
        )
        seen_keys = {str(p).lower() for p in sp_dirs}
        for up in scanner.discover_matching_user_site(host_python.version):
            if str(up).lower() not in seen_keys:
                sp_dirs.append(up)
                seen_keys.add(str(up).lower())

        scanned = scanner.ScannedEnv(
            path=str(py_root),
            python_version=host_python.version,
            disk_bytes=0,
            broken=False,
            kind="system_python",
            executable=str(host_python.path),
            site_packages=tuple(str(p) for p in sp_dirs),
        )
        direct_recs = scanner.list_packages_direct(scanned, site_packages_dirs=sp_dirs)
        if direct_recs:
            pkgs: list[InstalledPackage] = []
            for rec in direct_recs:
                name = str(rec.get("name") or "")
                if not name:
                    continue
                pkgs.append(
                    InstalledPackage(
                        name=name,
                        normalized_name=canonicalize_name(name),
                        version=str(rec.get("version") or ""),
                        role="orphan",
                        claimed_by=(),
                        scope=str(rec.get("scope") or "global"),
                    )
                )
            return pkgs

        try:
            fallback = self.uv.list_packages(host_python.path)
            return [
                InstalledPackage(
                    name=p.name,
                    normalized_name=p.normalized_name,
                    version=p.version,
                    role=p.role,
                    claimed_by=p.claimed_by,
                    scope=p.scope or "global",
                )
                for p in fallback
            ]
        except Exception:
            return []

    # ------------------------------------------------------------------
    # Tier 2: Managed Virtual Environment Package Inventory
    # ------------------------------------------------------------------

    def inspect_environment_packages(self, env_id: str) -> list[InstalledPackage]:
        """Inspect a managed venv and classify each package as claimed, transitive, or orphan."""
        env_rec = self.registry.get_environment(env_id)
        py_exe = venv_python_path(env_rec.venv_path)
        raw_pkgs = self.uv.list_packages(py_exe)
        claims = self.registry.list_claims(env_id=env_id)

        owners_by_pkg: dict[str, list[str]] = {}
        for claim in claims:
            label = f"{claim.owner_type}:{claim.owner_id} ({claim.specifier})"
            owners_by_pkg.setdefault(claim.normalized_name, []).append(label)

        # If there are no claims at all, every installed package is unclaimed/orphan.
        has_any_claims = len(claims) > 0
        classified: list[InstalledPackage] = []
        for pkg in raw_pkgs:
            owners = tuple(owners_by_pkg.get(pkg.normalized_name, ()))
            if owners:
                role = "claimed"
            elif has_any_claims:
                role = "transitive"
            else:
                role = "orphan"
            classified.append(
                InstalledPackage(
                    name=pkg.name,
                    normalized_name=pkg.normalized_name,
                    version=pkg.version,
                    role=role,
                    claimed_by=owners,
                )
            )
        return classified

    # ------------------------------------------------------------------
    # Tier 3: Mounted Micro-App & Extension Requirement Audit
    # ------------------------------------------------------------------

    def inspect_app_requirements(self, app_id: str) -> list[AppRequirementStatus]:
        """Compare an app's (and its enabled extensions') claims against its bound venv."""
        app = self.registry.get_app(app_id)
        env_rec = self.registry.get_environment(app.env_id)
        py_exe = venv_python_path(env_rec.venv_path)
        installed_map = {p.normalized_name: p.version for p in self.uv.list_packages(py_exe)}

        relevant_claims: list[RequirementClaim] = list(
            self.registry.list_claims(env_id=app.env_id, owner_type="app", owner_id=app_id)
        )
        for ext in self.registry.list_extensions(parent_app_id=app_id, only_enabled=True):
            relevant_claims.extend(
                self.registry.list_claims(
                    env_id=ext.env_id, owner_type="extension", owner_id=ext.ext_id
                )
            )

        statuses: list[AppRequirementStatus] = []
        for claim in relevant_claims:
            installed_ver = installed_map.get(claim.normalized_name)
            owner_label = f"{claim.owner_type}:{claim.owner_id}"
            if installed_ver is None:
                state = "missing"
            else:
                req = Requirement(claim.specifier)
                try:
                    ok = Version(installed_ver) in req.specifier
                except InvalidVersion:
                    ok = True
                state = "satisfied" if ok else "version_mismatch"
            statuses.append(
                AppRequirementStatus(
                    normalized_name=claim.normalized_name,
                    specifier=claim.specifier,
                    owner_label=owner_label,
                    installed_version=installed_ver,
                    status=state,
                )
            )
        return statuses

    # ------------------------------------------------------------------
    # Joint-Claim Solver Gate & Mandatory Transfer into Venv
    # ------------------------------------------------------------------

    def _build_joint_claims(
        self,
        env_id: str,
        *,
        incoming_owner: tuple[OwnerType, str] | None = None,
        incoming_specs: Iterable[str] | None = None,
        incoming_source: ClaimSource = "manual",
    ) -> list[RequirementClaim]:
        existing = self.registry.list_claims(env_id=env_id)
        merged: list[RequirementClaim] = []

        for claim in existing:
            if incoming_owner is not None and (claim.owner_type, claim.owner_id) == incoming_owner:
                continue
            merged.append(claim)

        if incoming_owner is not None and incoming_specs is not None:
            owner_type, owner_id = incoming_owner
            deduped: dict[str, str] = {}
            for raw in incoming_specs:
                norm_name, clean_spec = parse_requirement_spec(raw)
                deduped[norm_name] = clean_spec
            for norm_name, clean_spec in sorted(deduped.items()):
                merged.append(
                    RequirementClaim(
                        env_id=env_id,
                        owner_type=owner_type,
                        owner_id=owner_id,
                        normalized_name=norm_name,
                        specifier=clean_spec,
                        source=incoming_source,
                    )
                )
        return merged

    def plan_transfer(
        self,
        env_id: str,
        *,
        incoming_owner: tuple[OwnerType, str] | None = None,
        incoming_specs: Iterable[str] | None = None,
        incoming_source: ClaimSource = "manual",
        extra_uv_args: Sequence[str] = (),
    ) -> DependencyPlan:
        """Dry-run resolve all active + incoming claims for env_id without mutating disk."""
        env_rec = self.registry.get_environment(env_id)
        assert_isolated_from_self_runtime(env_rec.venv_path)
        py_exe = venv_python_path(env_rec.venv_path)

        joint_claims = self._build_joint_claims(
            env_id,
            incoming_owner=incoming_owner,
            incoming_specs=incoming_specs,
            incoming_source=incoming_source,
        )
        return self.uv.dry_run_install(
            env_id=env_id,
            python_path=py_exe,
            joint_claims=joint_claims,
            extra_args=extra_uv_args,
        )

    def apply_transfer(
        self,
        env_id: str,
        *,
        incoming_owner: tuple[OwnerType, str] | None = None,
        incoming_specs: Iterable[str] | None = None,
        incoming_source: ClaimSource = "manual",
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> DependencyPlan:
        """Transfer dependencies into env_id under lock, blocking conflicts and unapproved drift.

        Guarantees:
        1. Physical self-isolation is re-verified before writing to site-packages.
        2. Joint-claim conflicts raise DependencyConflictError BEFORE mutating disk.
        3. Mutations to existing installed versions raise VersionDriftConfirmationRequired
           unless allow_drift=True.
        4. Pre-mutation freeze snapshot is recorded in transactions; failure triggers
           clean status recovery and transaction failure logging.
        """
        env_rec = self.registry.get_environment(env_id)
        assert_isolated_from_self_runtime(env_rec.venv_path)
        py_exe = venv_python_path(env_rec.venv_path)

        with self.locks.env_lock(env_id):
            plan = self.plan_transfer(
                env_id,
                incoming_owner=incoming_owner,
                incoming_specs=incoming_specs,
                incoming_source=incoming_source,
                extra_uv_args=extra_uv_args,
            )

            if plan.has_drift and not allow_drift:
                raise VersionDriftConfirmationRequired(plan)

            if plan.is_noop:
                if incoming_owner is not None and incoming_specs is not None:
                    self.registry.replace_owner_claims(
                        env_id=env_id,
                        owner_type=incoming_owner[0],
                        owner_id=incoming_owner[1],
                        specifiers=incoming_specs,
                        source=incoming_source,
                    )
                return plan

            before_freeze = self.uv.freeze_packages(py_exe)
            tx_id = self.registry.begin_transaction(
                "pkg_sync", env_id, before_snapshot={"freeze": before_freeze}
            )
            self.registry.set_environment_status(env_id, "mutating")

            try:
                specifiers = [c.specifier for c in plan.joint_claims]
                self.uv.install_requirements(
                    python_path=py_exe,
                    specifiers=specifiers,
                    extra_args=extra_uv_args,
                    on_output=on_output,
                    cancel_token=cancel_token,
                )

                ok, check_detail = self.uv.check_environment(py_exe)
                if not ok:
                    raise DependencyConflictError(
                        env_id=env_id,
                        message=(
                            f"Post-install integrity check failed for '{env_id}': {check_detail}"
                        ),
                        joint_claims=list(plan.joint_claims),
                        solver_output=check_detail,
                    )

                if incoming_owner is not None and incoming_specs is not None:
                    self.registry.replace_owner_claims(
                        env_id=env_id,
                        owner_type=incoming_owner[0],
                        owner_id=incoming_owner[1],
                        specifiers=incoming_specs,
                        source=incoming_source,
                    )

                after_freeze = self.uv.freeze_packages(py_exe)
                self.registry.set_environment_status(env_id, "ready")
                self.registry.finish_transaction(
                    tx_id, "committed", after_snapshot={"freeze": after_freeze}
                )
                return plan
            except Exception as exc:
                self.registry.finish_transaction(tx_id, "failed", error_message=str(exc))
                # Restore status cleanly if environment integrity still holds.
                ok_after, _ = self.uv.check_environment(py_exe)
                self.registry.set_environment_status(env_id, "ready" if ok_after else "broken")
                raise

    def format_conflict_report(self, err: DependencyConflictError) -> str:
        """Render a clear human-readable provenance breakdown for a DependencyConflictError."""
        lines = [f"Conflict blocked in environment '{err.env_id}':"]
        by_pkg: dict[str, list[RequirementClaim]] = {}
        for claim in err.joint_claims:
            by_pkg.setdefault(claim.normalized_name, []).append(claim)
        for pkg_name in sorted(by_pkg.keys()):
            owners = ", ".join(
                f"{c.owner_type}:{c.owner_id} -> {c.specifier}" for c in by_pkg[pkg_name]
            )
            lines.append(f"  - {canonicalize_name(pkg_name)}: {owners}")
        if err.solver_output:
            lines.append("Solver diagnostics:")
            lines.append(err.solver_output)
        return "\n".join(lines)
