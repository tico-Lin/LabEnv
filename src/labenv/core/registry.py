"""SQLite (WAL) logical registry with structural anti-duplicate binding and transaction journal."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from labenv.core.errors import (
    AppNotFoundError,
    DuplicateAppError,
    DuplicatePathError,
    EnvNotFoundError,
    ExtensionNotFoundError,
    ValidationError,
)
from labenv.core.models import (
    AppRecord,
    ClaimSource,
    ConsentStatus,
    CwdPolicy,
    EntryType,
    EnvRecord,
    EnvStatus,
    ExtensionRecord,
    OwnerType,
    RequirementClaim,
    TransactionRecord,
    TransactionStatus,
    TransactionType,
    UpdateCacheRecord,
    UpdateTargetType,
)
from labenv.core.paths import (
    assert_isolated_from_self_runtime,
    canonicalize_path,
    path_comparison_key,
)
from labenv.core.validators import (
    parse_requirement_spec,
    validate_github_repo,
    validate_kebab_id,
    validate_semver,
)

SCHEMA_VERSION = 2

SCHEMA_V1_DDL = """
CREATE TABLE IF NOT EXISTS environments (
    env_id          TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    python_version  TEXT NOT NULL,
    venv_path       TEXT NOT NULL,
    venv_path_key   TEXT NOT NULL UNIQUE,
    is_managed      INTEGER NOT NULL DEFAULT 1,
    status          TEXT NOT NULL DEFAULT 'ready'
                    CHECK (status IN ('ready', 'mutating', 'broken')),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS apps (
    app_id                TEXT PRIMARY KEY,
    display_name          TEXT NOT NULL,
    install_root          TEXT NOT NULL,
    binding_anchor_key    TEXT NOT NULL UNIQUE,
    entry_type            TEXT NOT NULL
                          CHECK (entry_type IN ('script', 'module', 'console_script')),
    entry_target          TEXT NOT NULL,
    cwd_policy            TEXT NOT NULL DEFAULT 'caller'
                          CHECK (cwd_policy IN ('caller', 'app_root')),
    env_id                TEXT NOT NULL REFERENCES environments(env_id) ON DELETE RESTRICT,
    installed_version     TEXT,
    integration_tier      INTEGER NOT NULL DEFAULT 1 CHECK (integration_tier IN (1, 2, 3)),
    github_repo           TEXT,
    consent_status        TEXT NOT NULL DEFAULT 'approved'
                          CHECK (consent_status IN ('approved', 'pending', 'revoked')),
    preserve_paths_json   TEXT NOT NULL DEFAULT '[]',
    healthcheck_args_json TEXT NOT NULL DEFAULT '[]',
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS extensions (
    ext_id              TEXT PRIMARY KEY,
    parent_app_id       TEXT REFERENCES apps(app_id) ON DELETE CASCADE,
    display_name        TEXT NOT NULL,
    install_root        TEXT NOT NULL,
    install_root_key    TEXT NOT NULL UNIQUE,
    entry_target        TEXT NOT NULL,
    env_id              TEXT NOT NULL REFERENCES environments(env_id) ON DELETE RESTRICT,
    installed_version   TEXT,
    github_repo         TEXT,
    enabled             INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS requirement_claims (
    claim_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    env_id          TEXT NOT NULL REFERENCES environments(env_id) ON DELETE CASCADE,
    owner_type      TEXT NOT NULL CHECK (owner_type IN ('app', 'extension', 'manual')),
    owner_id        TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    specifier       TEXT NOT NULL,
    source          TEXT NOT NULL
                    CHECK (source IN ('manifest', 'pyproject', 'requirements_txt', 'pep723', 'manual')),
    UNIQUE (env_id, owner_type, owner_id, normalized_name)
);

CREATE TABLE IF NOT EXISTS update_cache (
    target_type       TEXT NOT NULL CHECK (target_type IN ('manager', 'extension', 'app')),
    target_id         TEXT NOT NULL,
    github_repo       TEXT NOT NULL,
    etag              TEXT,
    latest_version    TEXT,
    release_notes     TEXT,
    asset_url         TEXT,
    asset_sha256      TEXT,
    release_meta_json TEXT,
    checked_at        TEXT NOT NULL,
    PRIMARY KEY (target_type, target_id)
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id                TEXT PRIMARY KEY,
    tx_type              TEXT NOT NULL
                         CHECK (tx_type IN ('pkg_sync', 'update_manager', 'update_app', 'update_ext')),
    target_id            TEXT NOT NULL,
    status               TEXT NOT NULL
                         CHECK (status IN ('pending', 'committed', 'rolled_back', 'failed')),
    before_snapshot_json TEXT,
    after_snapshot_json  TEXT,
    error_message        TEXT,
    created_at           TEXT NOT NULL,
    finished_at          TEXT
);

CREATE INDEX IF NOT EXISTS idx_apps_env_id ON apps(env_id);
CREATE INDEX IF NOT EXISTS idx_extensions_parent ON extensions(parent_app_id);
CREATE INDEX IF NOT EXISTS idx_claims_env_owner ON requirement_claims(env_id, owner_type, owner_id);
CREATE INDEX IF NOT EXISTS idx_transactions_status ON transactions(status);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_binding_anchor_key(
    install_root: Path,
    *,
    is_single_file: bool,
    entry_target: str,
) -> str:
    """Compute canonical anti-duplicate path anchor key.

    Standalone Tier-1 single-file scripts anchor on the script file itself so multiple
    unrelated scripts can coexist in a shared folder without colliding, while project
    directories anchor on their canonical directory root.
    """
    if is_single_file:
        script_path = canonicalize_path(install_root / entry_target)
        return f"file:{path_comparison_key(script_path)}"
    return f"dir:{path_comparison_key(canonicalize_path(install_root))}"


class Registry:
    """Thread-safe, multi-process-safe SQLite (WAL) registry for LabEnv."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = canonicalize_path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + SCHEMA_V1_DDL
                    + f"\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;\n"
                )
            elif version == 1:
                conn.executescript(
                    "BEGIN IMMEDIATE;\n"
                    "ALTER TABLE update_cache ADD COLUMN release_meta_json TEXT;\n"
                    f"PRAGMA user_version = {SCHEMA_VERSION};\n"
                    "COMMIT;\n"
                )
            elif version > SCHEMA_VERSION:
                raise ValidationError(
                    f"Registry database schema version {version} is newer than supported "
                    f"version {SCHEMA_VERSION}. Please upgrade LabEnv."
                )
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Environments
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_env(row: sqlite3.Row) -> EnvRecord:
        return EnvRecord(
            env_id=row["env_id"],
            display_name=row["display_name"],
            python_version=row["python_version"],
            venv_path=Path(row["venv_path"]),
            is_managed=bool(row["is_managed"]),
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def register_environment(
        self,
        env_id: str,
        venv_path: Path | str,
        python_version: str,
        *,
        display_name: str | None = None,
        is_managed: bool = True,
        enforce_self_isolation: bool = True,
    ) -> EnvRecord:
        validated_id = validate_kebab_id(env_id, field_name="env_id")
        canonical_venv = (
            assert_isolated_from_self_runtime(venv_path)
            if enforce_self_isolation
            else canonicalize_path(venv_path)
        )
        venv_key = path_comparison_key(canonical_venv)
        now = _utc_now()
        name = (display_name or validated_id).strip()

        with self._write_tx() as conn:
            existing_id = conn.execute(
                "SELECT * FROM environments WHERE env_id = ?", (validated_id,)
            ).fetchone()
            if existing_id is not None:
                if existing_id["venv_path_key"] == venv_key:
                    return self._row_to_env(existing_id)
                raise ValidationError(
                    f"Environment '{validated_id}' already exists at '{existing_id['venv_path']}'."
                )

            existing_path = conn.execute(
                "SELECT env_id FROM environments WHERE venv_path_key = ?", (venv_key,)
            ).fetchone()
            if existing_path is not None:
                raise ValidationError(
                    f"Virtual environment path '{canonical_venv}' is already registered as "
                    f"'{existing_path['env_id']}'."
                )

            conn.execute(
                """
                INSERT INTO environments
                    (env_id, display_name, python_version, venv_path, venv_path_key,
                     is_managed, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'ready', ?, ?)
                """,
                (
                    validated_id,
                    name,
                    python_version.strip(),
                    str(canonical_venv),
                    venv_key,
                    1 if is_managed else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM environments WHERE env_id = ?", (validated_id,)
            ).fetchone()
            return self._row_to_env(row)

    def get_environment(self, env_id: str) -> EnvRecord:
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if row is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")
            return self._row_to_env(row)

    def list_environments(self) -> list[EnvRecord]:
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM environments ORDER BY env_id ASC"
            ).fetchall()
            return [self._row_to_env(r) for r in rows]

    def set_environment_status(self, env_id: str, status: EnvStatus) -> None:
        now = _utc_now()
        with self._write_tx() as conn:
            cur = conn.execute(
                "UPDATE environments SET status = ?, updated_at = ? WHERE env_id = ?",
                (status, now, env_id),
            )
            if cur.rowcount == 0:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")

    def delete_environment(self, env_id: str) -> None:
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT env_id FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if existing is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")
            try:
                conn.execute("DELETE FROM environments WHERE env_id = ?", (env_id,))
            except sqlite3.IntegrityError as exc:
                raise ValidationError(
                    f"Cannot delete environment '{env_id}' while apps or extensions are still bound to it."
                ) from exc

    def remove_environment_atomic(
        self,
        env_id: str,
        *,
        unbind_apps: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Atomically remove an environment row, optionally unbinding apps and extensions first."""
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT env_id FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if existing is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")

            bound_apps = [
                r["app_id"]
                for r in conn.execute(
                    "SELECT app_id FROM apps WHERE env_id = ? ORDER BY app_id",
                    (env_id,),
                ).fetchall()
            ]
            bound_exts = [
                r["ext_id"]
                for r in conn.execute(
                    "SELECT ext_id FROM extensions WHERE env_id = ? ORDER BY ext_id",
                    (env_id,),
                ).fetchall()
            ]
            if (bound_apps or bound_exts) and not unbind_apps:
                details: list[str] = []
                if bound_apps:
                    details.append(f"apps={bound_apps}")
                if bound_exts:
                    details.append(f"extensions={bound_exts}")
                raise ValidationError(
                    f"Cannot remove environment '{env_id}' while bindings still exist "
                    f"({', '.join(details)}). Pass unbind_apps=True to unbind them first."
                )

            if unbind_apps:
                all_exts: set[str] = set(bound_exts)
                for app_id in bound_apps:
                    child_exts = conn.execute(
                        "SELECT ext_id FROM extensions WHERE parent_app_id = ?",
                        (app_id,),
                    ).fetchall()
                    all_exts.update(r["ext_id"] for r in child_exts)

                conn.execute("DELETE FROM requirement_claims WHERE env_id = ?", (env_id,))
                for app_id in bound_apps:
                    conn.execute(
                        "DELETE FROM requirement_claims WHERE owner_type = 'app' AND owner_id = ?",
                        (app_id,),
                    )
                for ext_id in all_exts:
                    conn.execute(
                        "DELETE FROM requirement_claims "
                        "WHERE owner_type = 'extension' AND owner_id = ?",
                        (ext_id,),
                    )
                conn.execute("DELETE FROM extensions WHERE env_id = ?", (env_id,))
                conn.execute("DELETE FROM apps WHERE env_id = ?", (env_id,))

            conn.execute("DELETE FROM environments WHERE env_id = ?", (env_id,))
            return tuple(bound_apps), tuple(bound_exts)

    def transfer_environment_bindings(
        self,
        source_env_id: str,
        target_env_id: str,
        *,
        delete_source_row: bool = False,
    ) -> tuple[int, int, int]:
        """Atomically move apps, extensions, and claims from source_env_id to target_env_id."""
        if source_env_id == target_env_id:
            raise ValidationError("Source and target environments must be different.")
        now = _utc_now()
        with self._write_tx() as conn:
            for eid in (source_env_id, target_env_id):
                if conn.execute(
                    "SELECT 1 FROM environments WHERE env_id = ?", (eid,)
                ).fetchone() is None:
                    raise EnvNotFoundError(f"Environment '{eid}' is not registered.")

            apps_cur = conn.execute(
                "UPDATE apps SET env_id = ?, updated_at = ? WHERE env_id = ?",
                (target_env_id, now, source_env_id),
            )
            exts_cur = conn.execute(
                "UPDATE extensions SET env_id = ?, updated_at = ? WHERE env_id = ?",
                (target_env_id, now, source_env_id),
            )

            # Deduplicate claims on (target_env_id, owner_type, owner_id, normalized_name).
            src_claims = conn.execute(
                "SELECT claim_id, owner_type, owner_id, normalized_name, specifier, source "
                "FROM requirement_claims WHERE env_id = ?",
                (source_env_id,),
            ).fetchall()
            claims_moved = 0
            for row in src_claims:
                dup = conn.execute(
                    "SELECT 1 FROM requirement_claims "
                    "WHERE env_id = ? AND owner_type = ? AND owner_id = ? AND normalized_name = ?",
                    (target_env_id, row["owner_type"], row["owner_id"], row["normalized_name"]),
                ).fetchone()
                if dup is None:
                    conn.execute(
                        "UPDATE requirement_claims SET env_id = ? WHERE claim_id = ?",
                        (target_env_id, row["claim_id"]),
                    )
                    claims_moved += 1
                else:
                    conn.execute(
                        "DELETE FROM requirement_claims WHERE claim_id = ?",
                        (row["claim_id"],),
                    )

            if delete_source_row:
                conn.execute("DELETE FROM environments WHERE env_id = ?", (source_env_id,))

            return int(apps_cur.rowcount or 0), int(exts_cur.rowcount or 0), claims_moved

    # ------------------------------------------------------------------
    # Logical Micro-Apps (Non-Path Primary Key + Anti-Duplicate Guard)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_app(row: sqlite3.Row) -> AppRecord:
        return AppRecord(
            app_id=row["app_id"],
            display_name=row["display_name"],
            install_root=Path(row["install_root"]),
            binding_anchor_key=row["binding_anchor_key"],
            entry_type=row["entry_type"],
            entry_target=row["entry_target"],
            cwd_policy=row["cwd_policy"],
            env_id=row["env_id"],
            installed_version=row["installed_version"],
            integration_tier=int(row["integration_tier"]),
            github_repo=row["github_repo"],
            consent_status=row["consent_status"],
            preserve_paths=tuple(json.loads(row["preserve_paths_json"])),
            healthcheck_args=tuple(json.loads(row["healthcheck_args_json"])),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def bind_app(
        self,
        *,
        app_id: str,
        install_root: Path | str,
        entry_type: EntryType,
        entry_target: str,
        env_id: str,
        is_single_file: bool = False,
        display_name: str | None = None,
        cwd_policy: CwdPolicy = "caller",
        installed_version: str | None = None,
        integration_tier: int = 1,
        github_repo: str | None = None,
        consent_status: ConsentStatus = "approved",
        preserve_paths: Iterable[str] = (),
        healthcheck_args: Iterable[str] = (),
    ) -> tuple[AppRecord, bool]:
        """Bind a logical app_id to an environment.

        Returns (AppRecord, created):
        - If app_id is already bound to the SAME canonical anchor, reuses and refreshes
          that single binding (created=False) without creating duplicate rows.
        - If app_id is already bound to a DIFFERENT canonical anchor, raises
          DuplicateAppError (preventing silent duplication or path hijacking).
        - If the canonical anchor is already owned by another app_id, raises
          DuplicatePathError.
        """
        validated_id = validate_kebab_id(app_id, field_name="app_id")
        validated_ver = validate_semver(installed_version)
        validated_repo = validate_github_repo(github_repo)
        if integration_tier not in (1, 2, 3):
            raise ValidationError("integration_tier must be 1, 2, or 3.")

        canonical_root = canonicalize_path(install_root)
        anchor_key = compute_binding_anchor_key(
            canonical_root,
            is_single_file=is_single_file,
            entry_target=entry_target,
        )
        name = (display_name or validated_id).strip()
        preserve_json = json.dumps(list(preserve_paths), ensure_ascii=False)
        hc_json = json.dumps(list(healthcheck_args), ensure_ascii=False)
        now = _utc_now()

        with self._write_tx() as conn:
            env_row = conn.execute(
                "SELECT env_id FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if env_row is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")

            existing_by_id = conn.execute(
                "SELECT * FROM apps WHERE app_id = ?", (validated_id,)
            ).fetchone()
            if existing_by_id is not None:
                if existing_by_id["binding_anchor_key"] != anchor_key:
                    raise DuplicateAppError(
                        validated_id,
                        Path(existing_by_id["install_root"]),
                        canonical_root,
                    )
                # Same logical app & same anchor -> enforce reuse without duplicating.
                conn.execute(
                    """
                    UPDATE apps
                    SET display_name = ?, entry_type = ?, entry_target = ?,
                        cwd_policy = ?, env_id = ?, installed_version = ?,
                        integration_tier = ?, github_repo = ?, consent_status = ?,
                        preserve_paths_json = ?, healthcheck_args_json = ?,
                        updated_at = ?
                    WHERE app_id = ?
                    """,
                    (
                        name,
                        entry_type,
                        entry_target,
                        cwd_policy,
                        env_id,
                        validated_ver,
                        integration_tier,
                        validated_repo,
                        consent_status,
                        preserve_json,
                        hc_json,
                        now,
                        validated_id,
                    ),
                )
                refreshed = conn.execute(
                    "SELECT * FROM apps WHERE app_id = ?", (validated_id,)
                ).fetchone()
                return self._row_to_app(refreshed), False

            existing_by_anchor = conn.execute(
                "SELECT app_id FROM apps WHERE binding_anchor_key = ?", (anchor_key,)
            ).fetchone()
            if existing_by_anchor is not None:
                raise DuplicatePathError(
                    canonical_root / entry_target if is_single_file else canonical_root,
                    existing_by_anchor["app_id"],
                )

            conn.execute(
                """
                INSERT INTO apps
                    (app_id, display_name, install_root, binding_anchor_key,
                     entry_type, entry_target, cwd_policy, env_id,
                     installed_version, integration_tier, github_repo,
                     consent_status, preserve_paths_json, healthcheck_args_json,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    validated_id,
                    name,
                    str(canonical_root),
                    anchor_key,
                    entry_type,
                    entry_target,
                    cwd_policy,
                    env_id,
                    validated_ver,
                    integration_tier,
                    validated_repo,
                    consent_status,
                    preserve_json,
                    hc_json,
                    now,
                    now,
                ),
            )
            inserted = conn.execute(
                "SELECT * FROM apps WHERE app_id = ?", (validated_id,)
            ).fetchone()
            return self._row_to_app(inserted), True

    def relocate_app(
        self,
        app_id: str,
        new_install_root: Path | str,
        *,
        is_single_file: bool = False,
        entry_type: EntryType | None = None,
        entry_target: str | None = None,
        installed_version: str | None = None,
        integration_tier: int | None = None,
    ) -> AppRecord:
        """Move an existing logical app_id to a new path/entry while preserving its identity,
        environment binding, requirement claims, extensions, and isolated app_data."""
        canonical_root = canonicalize_path(new_install_root)
        now = _utc_now()

        with self._write_tx() as conn:
            row = conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
            if row is None:
                raise AppNotFoundError(f"Logical app '{app_id}' is not registered.")

            eff_entry_type = entry_type or row["entry_type"]
            eff_entry_target = entry_target or row["entry_target"]
            eff_version = (
                validate_semver(installed_version)
                if installed_version is not None
                else row["installed_version"]
            )
            eff_tier = integration_tier if integration_tier is not None else row["integration_tier"]

            new_anchor = compute_binding_anchor_key(
                canonical_root,
                is_single_file=is_single_file,
                entry_target=eff_entry_target,
            )

            conflict = conn.execute(
                "SELECT app_id FROM apps WHERE binding_anchor_key = ? AND app_id != ?",
                (new_anchor, app_id),
            ).fetchone()
            if conflict is not None:
                raise DuplicatePathError(canonical_root, conflict["app_id"])

            conn.execute(
                """
                UPDATE apps
                SET install_root = ?, binding_anchor_key = ?,
                    entry_type = ?, entry_target = ?,
                    installed_version = ?, integration_tier = ?,
                    updated_at = ?
                WHERE app_id = ?
                """,
                (
                    str(canonical_root),
                    new_anchor,
                    eff_entry_type,
                    eff_entry_target,
                    eff_version,
                    eff_tier,
                    now,
                    app_id,
                ),
            )
            updated = conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
            return self._row_to_app(updated)

    def get_app(self, app_id: str) -> AppRecord:
        with self._read_conn() as conn:
            row = conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
            if row is None:
                raise AppNotFoundError(f"Logical app '{app_id}' is not registered.")
            return self._row_to_app(row)

    def find_app_by_path(self, target_path: Path | str) -> AppRecord | None:
        """Resolve a file or directory path back to its bound logical AppRecord."""
        canonical = canonicalize_path(target_path)
        file_key = f"file:{path_comparison_key(canonical)}"

        with self._read_conn() as conn:
            # 1. Exact single-file anchor match.
            row = conn.execute(
                "SELECT * FROM apps WHERE binding_anchor_key = ?", (file_key,)
            ).fetchone()
            if row is not None:
                return self._row_to_app(row)

            # 2. Exact or enclosing project directory match.
            candidates = [canonical, *canonical.parents]
            for directory in candidates:
                dir_key = f"dir:{path_comparison_key(directory)}"
                row = conn.execute(
                    "SELECT * FROM apps WHERE binding_anchor_key = ?", (dir_key,)
                ).fetchone()
                if row is not None:
                    return self._row_to_app(row)
        return None

    def list_apps(self, *, env_id: str | None = None) -> list[AppRecord]:
        with self._read_conn() as conn:
            if env_id is not None:
                rows = conn.execute(
                    "SELECT * FROM apps WHERE env_id = ? ORDER BY app_id ASC", (env_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM apps ORDER BY app_id ASC").fetchall()
            return [self._row_to_app(r) for r in rows]

    def set_app_consent(self, app_id: str, consent_status: ConsentStatus) -> None:
        now = _utc_now()
        with self._write_tx() as conn:
            cur = conn.execute(
                "UPDATE apps SET consent_status = ?, updated_at = ? WHERE app_id = ?",
                (consent_status, now, app_id),
            )
            if cur.rowcount == 0:
                raise AppNotFoundError(f"Logical app '{app_id}' is not registered.")

    def unbind_app(self, app_id: str) -> None:
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT app_id FROM apps WHERE app_id = ?", (app_id,)
            ).fetchone()
            if existing is None:
                raise AppNotFoundError(f"Logical app '{app_id}' is not registered.")
            # Clean up claims owned by this app and its child extensions.
            ext_ids = [
                r["ext_id"]
                for r in conn.execute(
                    "SELECT ext_id FROM extensions WHERE parent_app_id = ?", (app_id,)
                ).fetchall()
            ]
            for ext_id in ext_ids:
                conn.execute(
                    "DELETE FROM requirement_claims WHERE owner_type = 'extension' AND owner_id = ?",
                    (ext_id,),
                )
            conn.execute(
                "DELETE FROM requirement_claims WHERE owner_type = 'app' AND owner_id = ?",
                (app_id,),
            )
            conn.execute("DELETE FROM apps WHERE app_id = ?", (app_id,))

    # ------------------------------------------------------------------
    # Extensions
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_ext(row: sqlite3.Row) -> ExtensionRecord:
        return ExtensionRecord(
            ext_id=row["ext_id"],
            parent_app_id=row["parent_app_id"],
            display_name=row["display_name"],
            install_root=Path(row["install_root"]),
            entry_target=row["entry_target"],
            env_id=row["env_id"],
            installed_version=row["installed_version"],
            github_repo=row["github_repo"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def bind_extension(
        self,
        *,
        ext_id: str,
        install_root: Path | str,
        entry_target: str,
        env_id: str,
        parent_app_id: str | None = None,
        display_name: str | None = None,
        installed_version: str | None = None,
        github_repo: str | None = None,
        enabled: bool = True,
    ) -> tuple[ExtensionRecord, bool]:
        validated_id = validate_kebab_id(ext_id, field_name="ext_id")
        validated_ver = validate_semver(installed_version)
        validated_repo = validate_github_repo(github_repo)
        canonical_root = canonicalize_path(install_root)
        root_key = path_comparison_key(canonical_root)
        name = (display_name or validated_id).strip()
        now = _utc_now()

        with self._write_tx() as conn:
            if parent_app_id is not None:
                parent = conn.execute(
                    "SELECT app_id FROM apps WHERE app_id = ?", (parent_app_id,)
                ).fetchone()
                if parent is None:
                    raise AppNotFoundError(f"Parent app '{parent_app_id}' is not registered.")

            env_row = conn.execute(
                "SELECT env_id FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if env_row is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")

            existing = conn.execute(
                "SELECT * FROM extensions WHERE ext_id = ?", (validated_id,)
            ).fetchone()
            if existing is not None:
                if existing["install_root_key"] != root_key:
                    raise DuplicateAppError(
                        validated_id,
                        Path(existing["install_root"]),
                        canonical_root,
                    )
                conn.execute(
                    """
                    UPDATE extensions
                    SET parent_app_id = ?, display_name = ?, entry_target = ?,
                        env_id = ?, installed_version = ?, github_repo = ?,
                        enabled = ?, updated_at = ?
                    WHERE ext_id = ?
                    """,
                    (
                        parent_app_id,
                        name,
                        entry_target,
                        env_id,
                        validated_ver,
                        validated_repo,
                        1 if enabled else 0,
                        now,
                        validated_id,
                    ),
                )
                refreshed = conn.execute(
                    "SELECT * FROM extensions WHERE ext_id = ?", (validated_id,)
                ).fetchone()
                return self._row_to_ext(refreshed), False

            path_conflict = conn.execute(
                "SELECT ext_id FROM extensions WHERE install_root_key = ?", (root_key,)
            ).fetchone()
            if path_conflict is not None:
                raise DuplicatePathError(canonical_root, path_conflict["ext_id"])

            conn.execute(
                """
                INSERT INTO extensions
                    (ext_id, parent_app_id, display_name, install_root, install_root_key,
                     entry_target, env_id, installed_version, github_repo, enabled,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    validated_id,
                    parent_app_id,
                    name,
                    str(canonical_root),
                    root_key,
                    entry_target,
                    env_id,
                    validated_ver,
                    validated_repo,
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )
            inserted = conn.execute(
                "SELECT * FROM extensions WHERE ext_id = ?", (validated_id,)
            ).fetchone()
            return self._row_to_ext(inserted), True

    def list_extensions(
        self,
        *,
        parent_app_id: str | None = None,
        only_enabled: bool = False,
    ) -> list[ExtensionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if parent_app_id is not None:
            clauses.append("parent_app_id = ?")
            params.append(parent_app_id)
        if only_enabled:
            clauses.append("enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM extensions {where} ORDER BY ext_id ASC", params
            ).fetchall()
            return [self._row_to_ext(r) for r in rows]

    def unbind_extension(self, ext_id: str) -> None:
        with self._write_tx() as conn:
            cur = conn.execute("DELETE FROM extensions WHERE ext_id = ?", (ext_id,))
            if cur.rowcount == 0:
                raise ExtensionNotFoundError(f"Extension '{ext_id}' is not registered.")
            conn.execute(
                "DELETE FROM requirement_claims WHERE owner_type = 'extension' AND owner_id = ?",
                (ext_id,),
            )

    # ------------------------------------------------------------------
    # Requirement Claims (3-Tier Governance Ledger)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_claim(row: sqlite3.Row) -> RequirementClaim:
        return RequirementClaim(
            claim_id=int(row["claim_id"]),
            env_id=row["env_id"],
            owner_type=row["owner_type"],
            owner_id=row["owner_id"],
            normalized_name=row["normalized_name"],
            specifier=row["specifier"],
            source=row["source"],
        )

    def replace_owner_claims(
        self,
        *,
        env_id: str,
        owner_type: OwnerType,
        owner_id: str,
        specifiers: Iterable[str],
        source: ClaimSource,
    ) -> list[RequirementClaim]:
        """Atomically replace all dependency claims owned by (owner_type, owner_id) in env_id."""
        parsed: dict[str, str] = {}
        for raw in specifiers:
            norm_name, clean_spec = parse_requirement_spec(raw)
            parsed[norm_name] = clean_spec

        with self._write_tx() as conn:
            env_row = conn.execute(
                "SELECT env_id FROM environments WHERE env_id = ?", (env_id,)
            ).fetchone()
            if env_row is None:
                raise EnvNotFoundError(f"Environment '{env_id}' is not registered.")

            conn.execute(
                """
                DELETE FROM requirement_claims
                WHERE env_id = ? AND owner_type = ? AND owner_id = ?
                """,
                (env_id, owner_type, owner_id),
            )
            for norm_name, clean_spec in sorted(parsed.items()):
                conn.execute(
                    """
                    INSERT INTO requirement_claims
                        (env_id, owner_type, owner_id, normalized_name, specifier, source)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (env_id, owner_type, owner_id, norm_name, clean_spec, source),
                )
            rows = conn.execute(
                """
                SELECT * FROM requirement_claims
                WHERE env_id = ? AND owner_type = ? AND owner_id = ?
                ORDER BY normalized_name ASC
                """,
                (env_id, owner_type, owner_id),
            ).fetchall()
            return [self._row_to_claim(r) for r in rows]

    def list_claims(
        self,
        *,
        env_id: str | None = None,
        owner_type: OwnerType | None = None,
        owner_id: str | None = None,
    ) -> list[RequirementClaim]:
        clauses: list[str] = []
        params: list[Any] = []
        if env_id is not None:
            clauses.append("env_id = ?")
            params.append(env_id)
        if owner_type is not None:
            clauses.append("owner_type = ?")
            params.append(owner_type)
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read_conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM requirement_claims {where} ORDER BY normalized_name, owner_type, owner_id",
                params,
            ).fetchall()
            return [self._row_to_claim(r) for r in rows]

    # ------------------------------------------------------------------
    # Transaction Journal (Crash Recovery & Audit)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_tx(row: sqlite3.Row) -> TransactionRecord:
        return TransactionRecord(
            tx_id=row["tx_id"],
            tx_type=row["tx_type"],
            target_id=row["target_id"],
            status=row["status"],
            before_snapshot_json=row["before_snapshot_json"],
            after_snapshot_json=row["after_snapshot_json"],
            error_message=row["error_message"],
            created_at=row["created_at"],
            finished_at=row["finished_at"],
        )

    def begin_transaction(
        self,
        tx_type: TransactionType,
        target_id: str,
        *,
        before_snapshot: Any = None,
    ) -> str:
        tx_id = uuid.uuid4().hex
        now = _utc_now()
        before_json = (
            json.dumps(before_snapshot, ensure_ascii=False)
            if before_snapshot is not None
            else None
        )
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT INTO transactions
                    (tx_id, tx_type, target_id, status, before_snapshot_json, created_at)
                VALUES (?, ?, ?, 'pending', ?, ?)
                """,
                (tx_id, tx_type, target_id, before_json, now),
            )
        return tx_id

    def finish_transaction(
        self,
        tx_id: str,
        status: TransactionStatus,
        *,
        after_snapshot: Any = None,
        error_message: str | None = None,
    ) -> None:
        now = _utc_now()
        after_json = (
            json.dumps(after_snapshot, ensure_ascii=False)
            if after_snapshot is not None
            else None
        )
        with self._write_tx() as conn:
            conn.execute(
                """
                UPDATE transactions
                SET status = ?, after_snapshot_json = ?, error_message = ?, finished_at = ?
                WHERE tx_id = ?
                """,
                (status, after_json, error_message, now, tx_id),
            )

    def list_pending_transactions(self) -> list[TransactionRecord]:
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM transactions WHERE status = 'pending' ORDER BY created_at ASC"
            ).fetchall()
            return [self._row_to_tx(r) for r in rows]

    def get_transaction(self, tx_id: str) -> TransactionRecord | None:
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM transactions WHERE tx_id = ?", (tx_id,)
            ).fetchone()
            return self._row_to_tx(row) if row is not None else None

    def get_latest_transaction(
        self,
        tx_type: TransactionType,
        target_id: str,
        *,
        status: TransactionStatus | None = None,
    ) -> TransactionRecord | None:
        with self._read_conn() as conn:
            if status is not None:
                row = conn.execute(
                    """
                    SELECT * FROM transactions
                    WHERE tx_type = ? AND target_id = ? AND status = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT 1
                    """,
                    (tx_type, target_id, status),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM transactions
                    WHERE tx_type = ? AND target_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT 1
                    """,
                    (tx_type, target_id),
                ).fetchone()
            return self._row_to_tx(row) if row is not None else None

    # ------------------------------------------------------------------
    # Pure-Pointer A/B Slot Switching (No OS Symlinks / NTFS Junctions)
    # ------------------------------------------------------------------

    def commit_app_slot_switch(
        self,
        app_id: str,
        *,
        new_install_root: Path | str,
        is_single_file: bool = False,
        entry_type: EntryType | None = None,
        entry_target: str | None = None,
        cwd_policy: CwdPolicy | None = None,
        installed_version: str | None = None,
        integration_tier: int | None = None,
        display_name: str | None = None,
        github_repo: str | None = None,
        preserve_paths: Iterable[str] | None = None,
        healthcheck_args: Iterable[str] | None = None,
    ) -> AppRecord:
        """Atomically flip an app's active release slot pointer in SQLite (no symlinks)."""
        canonical_root = canonicalize_path(new_install_root)
        now = _utc_now()

        with self._write_tx() as conn:
            row = conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
            if row is None:
                raise AppNotFoundError(f"Logical app '{app_id}' is not registered.")

            eff_entry_type = entry_type or row["entry_type"]
            eff_entry_target = entry_target or row["entry_target"]
            eff_cwd = cwd_policy or row["cwd_policy"]
            eff_ver = (
                validate_semver(installed_version)
                if installed_version is not None
                else row["installed_version"]
            )
            eff_tier = integration_tier if integration_tier is not None else row["integration_tier"]
            eff_name = display_name.strip() if display_name else row["display_name"]
            eff_repo = (
                validate_github_repo(github_repo)
                if github_repo is not None
                else row["github_repo"]
            )
            eff_preserve = (
                json.dumps(list(preserve_paths), ensure_ascii=False)
                if preserve_paths is not None
                else row["preserve_paths_json"]
            )
            eff_hc = (
                json.dumps(list(healthcheck_args), ensure_ascii=False)
                if healthcheck_args is not None
                else row["healthcheck_args_json"]
            )

            new_anchor = compute_binding_anchor_key(
                canonical_root,
                is_single_file=is_single_file,
                entry_target=eff_entry_target,
            )
            conflict = conn.execute(
                "SELECT app_id FROM apps WHERE binding_anchor_key = ? AND app_id != ?",
                (new_anchor, app_id),
            ).fetchone()
            if conflict is not None:
                raise DuplicatePathError(canonical_root, conflict["app_id"])

            conn.execute(
                """
                UPDATE apps
                SET display_name = ?, install_root = ?, binding_anchor_key = ?,
                    entry_type = ?, entry_target = ?, cwd_policy = ?,
                    installed_version = ?, integration_tier = ?, github_repo = ?,
                    preserve_paths_json = ?, healthcheck_args_json = ?,
                    updated_at = ?
                WHERE app_id = ?
                """,
                (
                    eff_name,
                    str(canonical_root),
                    new_anchor,
                    eff_entry_type,
                    eff_entry_target,
                    eff_cwd,
                    eff_ver,
                    eff_tier,
                    eff_repo,
                    eff_preserve,
                    eff_hc,
                    now,
                    app_id,
                ),
            )
            updated = conn.execute("SELECT * FROM apps WHERE app_id = ?", (app_id,)).fetchone()
            return self._row_to_app(updated)

    def get_extension(self, ext_id: str) -> ExtensionRecord:
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM extensions WHERE ext_id = ?", (ext_id,)
            ).fetchone()
            if row is None:
                raise ExtensionNotFoundError(f"Extension '{ext_id}' is not registered.")
            return self._row_to_ext(row)

    def commit_extension_slot_switch(
        self,
        ext_id: str,
        *,
        new_install_root: Path | str,
        entry_target: str | None = None,
        installed_version: str | None = None,
        display_name: str | None = None,
        github_repo: str | None = None,
    ) -> ExtensionRecord:
        """Atomically flip an extension's active release slot pointer in SQLite (no symlinks)."""
        canonical_root = canonicalize_path(new_install_root)
        root_key = path_comparison_key(canonical_root)
        now = _utc_now()

        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT * FROM extensions WHERE ext_id = ?", (ext_id,)
            ).fetchone()
            if row is None:
                raise ExtensionNotFoundError(f"Extension '{ext_id}' is not registered.")

            conflict = conn.execute(
                "SELECT ext_id FROM extensions WHERE install_root_key = ? AND ext_id != ?",
                (root_key, ext_id),
            ).fetchone()
            if conflict is not None:
                raise DuplicatePathError(canonical_root, conflict["ext_id"])

            eff_entry = entry_target or row["entry_target"]
            eff_ver = (
                validate_semver(installed_version)
                if installed_version is not None
                else row["installed_version"]
            )
            eff_name = display_name.strip() if display_name else row["display_name"]
            eff_repo = (
                validate_github_repo(github_repo)
                if github_repo is not None
                else row["github_repo"]
            )

            conn.execute(
                """
                UPDATE extensions
                SET display_name = ?, install_root = ?, install_root_key = ?,
                    entry_target = ?, installed_version = ?, github_repo = ?,
                    updated_at = ?
                WHERE ext_id = ?
                """,
                (
                    eff_name,
                    str(canonical_root),
                    root_key,
                    eff_entry,
                    eff_ver,
                    eff_repo,
                    now,
                    ext_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM extensions WHERE ext_id = ?", (ext_id,)
            ).fetchone()
            return self._row_to_ext(updated)

    # ------------------------------------------------------------------
    # GitHub Update Metadata & ETag Cache
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_update_cache(row: sqlite3.Row) -> UpdateCacheRecord:
        return UpdateCacheRecord(
            target_type=row["target_type"],
            target_id=row["target_id"],
            github_repo=row["github_repo"],
            etag=row["etag"],
            latest_version=row["latest_version"],
            release_notes=row["release_notes"],
            asset_url=row["asset_url"],
            asset_sha256=row["asset_sha256"],
            checked_at=row["checked_at"],
        )

    def get_update_cache(
        self, target_type: UpdateTargetType, target_id: str
    ) -> tuple[UpdateCacheRecord, dict[str, Any] | None] | None:
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM update_cache WHERE target_type = ? AND target_id = ?",
                (target_type, target_id),
            ).fetchone()
            if row is None:
                return None
            meta = (
                json.loads(row["release_meta_json"])
                if row["release_meta_json"]
                else None
            )
            return self._row_to_update_cache(row), meta

    def upsert_update_cache(
        self,
        *,
        target_type: UpdateTargetType,
        target_id: str,
        github_repo: str,
        etag: str | None,
        latest_version: str | None,
        release_notes: str | None,
        asset_url: str | None,
        asset_sha256: str | None,
        release_meta: dict[str, Any] | None = None,
        checked_at: str | None = None,
    ) -> UpdateCacheRecord:
        ts = checked_at or _utc_now()
        meta_json = json.dumps(release_meta, ensure_ascii=False) if release_meta is not None else None
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT INTO update_cache
                    (target_type, target_id, github_repo, etag, latest_version,
                     release_notes, asset_url, asset_sha256, release_meta_json, checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_type, target_id) DO UPDATE SET
                    github_repo = excluded.github_repo,
                    etag = COALESCE(excluded.etag, update_cache.etag),
                    latest_version = COALESCE(excluded.latest_version, update_cache.latest_version),
                    release_notes = COALESCE(excluded.release_notes, update_cache.release_notes),
                    asset_url = COALESCE(excluded.asset_url, update_cache.asset_url),
                    asset_sha256 = COALESCE(excluded.asset_sha256, update_cache.asset_sha256),
                    release_meta_json = COALESCE(excluded.release_meta_json, update_cache.release_meta_json),
                    checked_at = excluded.checked_at
                """,
                (
                    target_type,
                    target_id,
                    github_repo,
                    etag,
                    latest_version,
                    release_notes,
                    asset_url,
                    asset_sha256,
                    meta_json,
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM update_cache WHERE target_type = ? AND target_id = ?",
                (target_type, target_id),
            ).fetchone()
            return self._row_to_update_cache(row)

