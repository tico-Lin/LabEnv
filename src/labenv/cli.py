"""Zero-Qt ultra-fast CLI Env Broker entrypoint (`labenv`).

Strictly avoids importing PySide6 or any GUI layer so `labenv run <app_id>` launches
micro-apps from any directory with minimal startup latency (~50ms).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

from labenv import __version__
from labenv.core.broker import LabEnvBroker
from labenv.core.errors import (
    DependencyConflictError,
    LabEnvError,
    VersionDriftConfirmationRequired,
)
from labenv.core.i18n import LANG_ENV_VAR, SUPPORTED_LOCALES, I18nCatalog


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="labenv",
        description="LabEnv: Lightweight Python virtual environment and micro-app governor.",
    )
    parser.add_argument("--version", action="version", version=f"labenv {__version__}")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Override LabEnv DATA_ROOT directory (or set LABENV_DATA_DIR).",
    )
    parser.add_argument(
        "--lang",
        choices=("system", *SUPPORTED_LOCALES),
        default=None,
        help="Display language (overrides LABENV_LANG and settings.json).",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Offline mode: pass --offline to uv and skip all GitHub requests.",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # env subcommands
    env_p = sub.add_parser("env", help="Manage centralized isolated virtual environments.")
    env_sub = env_p.add_subparsers(dest="env_cmd", required=True)

    env_create = env_sub.add_parser("create", help="Create a new isolated virtual environment.")
    env_create.add_argument("env_id", help="Kebab-case environment ID (e.g. science-py312).")
    env_create.add_argument("--python", default=None, help="Python version selector (e.g. 3.12).")
    env_create.add_argument("--name", default=None, help="Human-readable display name.")

    env_adopt = env_sub.add_parser("adopt", help="Adopt an existing isolated virtual environment.")
    env_adopt.add_argument("env_id", help="Kebab-case environment ID.")
    env_adopt.add_argument("venv_path", type=Path, help="Path to existing PEP 405 venv directory.")
    env_adopt.add_argument("--name", default=None, help="Human-readable display name.")

    env_sub.add_parser("list", help="List all registered virtual environments.")

    env_pkgs = env_sub.add_parser("packages", help="Inspect packages installed in an environment.")
    env_pkgs.add_argument("env_id", help="Environment ID.")

    env_scan = env_sub.add_parser("scan", help="Scan for existing virtual environments (read-only).")
    env_scan.add_argument("paths", nargs="*", type=Path, help="Root directories to scan.")
    env_scan.add_argument("--depth", type=int, default=None, help="Maximum directory depth (default: 4 quick/custom, 6 full).")
    env_scan.add_argument("--no-size", action="store_true", help="Skip disk usage measurement.")
    env_scan.add_argument("--full", action="store_true", help="Full-machine fixed-drive scan (no PATH required).")
    env_scan.add_argument(
        "--include-system",
        action="store_true",
        help="Include standalone/system Python interpreters and user-site packages (without PATH).",
    )
    env_scan.add_argument(
        "--include-tools",
        action="store_true",
        help="Include standalone pipx and uv tool environments.",
    )

    env_sub.add_parser("cache-prune", help="Run 'uv cache prune' (removes unused cache entries only).")

    env_merge = env_sub.add_parser("merge", help="Safely merge one virtual environment into another.")
    env_merge.add_argument("source_env_id", help="Source environment ID to merge from.")
    env_merge.add_argument("target_env_id", help="Target environment ID to merge into.")
    env_merge.add_argument(
        "--delete-source",
        action="store_true",
        help="Delete the source managed environment after successful transfer.",
    )
    env_merge.add_argument(
        "--allow-drift",
        action="store_true",
        help="Allow upgrading/downgrading existing packages in target environment.",
    )

    env_remove = env_sub.add_parser("remove", help="Safely remove a virtual environment.")
    env_remove.add_argument("env_id", help="Environment ID to remove.")
    env_remove.add_argument(
        "--delete-files",
        action="store_true",
        help="Also delete the physical virtual environment directory on disk.",
    )
    env_remove.add_argument(
        "--unbind-apps",
        action="store_true",
        help="Unbind any apps and extensions attached to this environment in the same transaction.",
    )

    # doctor
    doc_p = sub.add_parser("doctor", help="Print a redacted diagnostics report.")
    doc_p.add_argument("--export", type=Path, default=None, help="Write the JSON report to this file.")

    # validate
    val_p = sub.add_parser(
        "validate",
        help="Validate a script or app directory against the LabEnv integration standard.",
    )
    val_p.add_argument("target", type=Path, help="Path to a .py script or app directory.")
    val_p.add_argument(
        "--run-healthcheck",
        action="store_true",
        help="Execute --labenv-healthcheck (3s timeout) and verify its JSON response.",
    )

    # bind
    bind_p = sub.add_parser("bind", help="Bind a micro-app (single .py file or directory) to an env.")
    bind_p.add_argument("target", type=Path, help="Path to a .py script or micro-app directory.")
    bind_p.add_argument("--env", required=True, dest="env_id", help="Target virtual environment ID.")
    bind_p.add_argument("--app-id", default=None, help="Immutable kebab-case logical app_id.")
    bind_p.add_argument("--name", default=None, help="Human-readable display name.")
    bind_p.add_argument(
        "--cwd",
        choices=("caller", "app_root"),
        default=None,
        help="Working directory policy during execution.",
    )
    bind_p.add_argument(
        "--dep",
        action="append",
        default=[],
        dest="deps",
        help="Extra PEP 508 dependency to claim and transfer into the venv (repeatable).",
    )
    bind_p.add_argument(
        "--extra",
        action="append",
        default=[],
        dest="extras",
        help="Optional dependency group declared by the target to include (repeatable).",
    )
    bind_p.add_argument(
        "--sync",
        action="store_true",
        help="Immediately resolve and transfer declared dependencies into the venv.",
    )
    bind_p.add_argument(
        "--allow-drift",
        action="store_true",
        help="Allow upgrading/downgrading existing packages when syncing.",
    )

    # relocate
    reloc_p = sub.add_parser("relocate", help="Relocate an existing logical app_id to a new path.")
    reloc_p.add_argument("app_id", help="Existing logical app_id.")
    reloc_p.add_argument("new_target", type=Path, help="New script or project directory path.")

    # list
    sub.add_parser("list", help="List all bound logical micro-apps.")

    # sync
    sync_p = sub.add_parser("sync", help="Resolve and transfer all claims for an environment.")
    sync_p.add_argument("env_id", help="Target environment ID.")
    sync_p.add_argument("--dry-run", action="store_true", help="Show change plan without writing.")
    sync_p.add_argument(
        "--allow-drift",
        action="store_true",
        help="Approve changes to already-installed package versions.",
    )

    # run
    run_p = sub.add_parser("run", help="Launch a bound micro-app from any directory without .venv.")
    run_p.add_argument("target", help="Logical app_id or bound filesystem path.")
    run_p.add_argument(
        "app_args",
        nargs=argparse.REMAINDER,
        help="Arguments forwarded verbatim to the micro-app (prefix with '--' if needed).",
    )

    # inspect-host
    sub.add_parser("inspect-host", help="Read-only inspection of host Python interpreters.")

    # update (check / rollback / prune)
    upd_p = sub.add_parser("update", help="Controlled 3-tier GitHub update checks and rollback.")
    upd_sub = upd_p.add_subparsers(dest="upd_cmd", required=True)

    upd_check = upd_sub.add_parser("check", help="Check GitHub Releases without mutating files.")
    upd_check.add_argument("target_type", choices=("manager", "extension", "app"))
    upd_check.add_argument("target_id", help="Target ID (e.g. xas-plotter or labenv-manager).")
    upd_check.add_argument("--repo", default=None, help="Optional owner/repo override.")
    upd_check.add_argument("--force", action="store_true", help="Bypass cooldown cache.")

    upd_rb = upd_sub.add_parser("rollback", help="Atomically roll back active release slot.")
    upd_rb.add_argument("target_type", choices=("manager", "extension", "app"))
    upd_rb.add_argument("target_id")

    upd_prune = upd_sub.add_parser("prune", help="Safely prune idle old release slots.")
    upd_prune.add_argument("target_type", choices=("manager", "extension", "app"))
    upd_prune.add_argument("target_id")

    # ui (lazy import so core CLI stays 100% zero-Qt)
    sub.add_parser("ui", help="Launch the PySide6-Essentials desktop GUI (requires labenv[gui]).")

    return parser


def _resolve_cli_i18n(ns_lang: str | None, settings_lang: str | None = None) -> I18nCatalog:
    env_lang = os.environ.get(LANG_ENV_VAR)
    if ns_lang:
        return I18nCatalog(ns_lang)
    if env_lang and env_lang.strip():
        return I18nCatalog(env_lang.strip())
    if settings_lang:
        return I18nCatalog(settings_lang)
    return I18nCatalog("system")


def main(argv: Sequence[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = _build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)
    i18n = _resolve_cli_i18n(ns.lang)

    if ns.command == "ui":
        try:
            from labenv.ui.app import main as gui_main
        except ImportError:
            print(i18n.t("cli.error.missing_gui"), file=sys.stderr)
            return 1
        gui_args: list[str] = []
        if ns.data_dir is not None:
            gui_args.extend(["--data-dir", str(ns.data_dir)])
        if ns.lang is not None:
            gui_args.extend(["--lang", ns.lang])
        return gui_main(gui_args)

    try:
        broker = LabEnvBroker(data_root=ns.data_dir)
        if ns.offline:
            broker.set_offline_mode(True)
        i18n = _resolve_cli_i18n(ns.lang, broker.settings.language)

        if ns.command == "env":
            if ns.env_cmd == "create":
                rec = broker.create_environment(
                    ns.env_id, display_name=ns.name, python=ns.python
                )
                if ns.as_json:
                    print(
                        json.dumps(
                            {
                                "env_id": rec.env_id,
                                "python_version": rec.python_version,
                                "venv_path": str(rec.venv_path),
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print(
                        i18n.t(
                            "cli.env.created",
                            env_id=rec.env_id,
                            version=rec.python_version,
                            path=rec.venv_path,
                        )
                    )
                return 0

            if ns.env_cmd == "adopt":
                rec = broker.adopt_environment(
                    ns.env_id, ns.venv_path, display_name=ns.name
                )
                if ns.as_json:
                    print(
                        json.dumps(
                            {
                                "env_id": rec.env_id,
                                "python_version": rec.python_version,
                                "venv_path": str(rec.venv_path),
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print(
                        i18n.t("cli.env.adopted", env_id=rec.env_id, path=rec.venv_path)
                    )
                return 0

            if ns.env_cmd == "scan":
                from labenv.core.scanner import scan_environments

                mode = "full" if ns.full else ("custom" if ns.paths else "quick")
                found = scan_environments(
                    ns.paths or None,
                    max_depth=ns.depth,
                    with_size=not ns.no_size,
                    mode=mode,
                    include_system=ns.include_system,
                    include_tools=ns.include_tools,
                )
                if ns.as_json:
                    print(json.dumps([e.to_dict() for e in found], ensure_ascii=False))
                elif not found:
                    print(i18n.t("cli.scan.none"))
                else:
                    for e in found:
                        state = "broken" if e.broken else "ok"
                        extra = f"\ttool={e.tool_name}=={e.tool_version or '?'}" if e.tool_name else ""
                        print(
                            f"[{e.kind}]\t{e.path}\tPython {e.python_version or '?'}\t"
                            f"{e.disk_bytes // 1024} KiB\t[{state}]\t({e.source}){extra}"
                        )
                return 0

            if ns.env_cmd == "cache-prune":
                out = broker.uv.cache_prune()
                print(json.dumps({"output": out}) if ns.as_json else i18n.t("cli.cache.pruned"))
                return 0

            if ns.env_cmd == "merge":
                res = broker.merge_environments(
                    ns.source_env_id,
                    ns.target_env_id,
                    delete_source=ns.delete_source,
                    allow_drift=ns.allow_drift,
                )
                if ns.as_json:
                    print(
                        json.dumps(
                            {
                                "source_env_id": res.source_env_id,
                                "target_env_id": res.target_env_id,
                                "apps_moved": res.apps_moved,
                                "extensions_moved": res.extensions_moved,
                                "claims_moved": res.claims_moved,
                                "packages_changed": res.packages_changed,
                                "source_deleted": res.source_deleted,
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print(
                        i18n.t(
                            "cli.env.merged",
                            source=res.source_env_id,
                            target=res.target_env_id,
                            apps=res.apps_moved,
                        )
                    )
                return 0

            if ns.env_cmd == "remove":
                res = broker.remove_environment(
                    ns.env_id,
                    delete_files=ns.delete_files,
                    unbind_apps=ns.unbind_apps,
                )
                if ns.as_json:
                    print(
                        json.dumps(
                            {
                                "env_id": res.env_id,
                                "venv_path": str(res.venv_path),
                                "is_managed": res.is_managed,
                                "files_deleted": res.files_deleted,
                                "unbound_apps": list(res.unbound_apps),
                                "unbound_extensions": list(res.unbound_extensions),
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print(
                        i18n.t(
                            "cli.env.removed",
                            env_id=res.env_id,
                            files_deleted=str(res.files_deleted).lower(),
                        )
                    )
                return 0

            if ns.env_cmd == "list":
                envs = broker.registry.list_environments()
                if ns.as_json:
                    print(
                        json.dumps(
                            [
                                {
                                    "env_id": e.env_id,
                                    "python_version": e.python_version,
                                    "status": e.status,
                                    "venv_path": str(e.venv_path),
                                }
                                for e in envs
                            ],
                            ensure_ascii=False,
                        )
                    )
                else:
                    for e in envs:
                        print(f"{e.env_id}\tPython {e.python_version}\t[{e.status}]\t{e.venv_path}")
                return 0

            if ns.env_cmd == "packages":
                pkgs = broker.resolver.inspect_environment_packages(ns.env_id)
                if ns.as_json:
                    print(
                        json.dumps(
                            [
                                {
                                    "name": p.name,
                                    "version": p.version,
                                    "role": p.role,
                                    "claimed_by": list(p.claimed_by),
                                }
                                for p in pkgs
                            ],
                            ensure_ascii=False,
                        )
                    )
                else:
                    for p in pkgs:
                        owners = ", ".join(p.claimed_by) if p.claimed_by else "-"
                        print(f"{p.name}=={p.version}\t[{p.role}]\t{owners}")
                return 0

        if ns.command == "bind":
            app, created, plan = broker.bind_target(
                ns.target,
                env_id=ns.env_id,
                app_id=ns.app_id,
                display_name=ns.name,
                cwd_policy=ns.cwd,
                extra_dependencies=ns.deps,
                optional_groups=ns.extras,
                sync_dependencies=ns.sync,
                allow_drift=ns.allow_drift,
            )
            action = "Bound" if created else "Reused existing binding for"
            if ns.as_json:
                print(
                    json.dumps(
                        {
                            "app_id": app.app_id,
                            "created": created,
                            "env_id": app.env_id,
                            "integration_tier": app.integration_tier,
                            "install_root": str(app.install_root),
                            "entry_target": app.entry_target,
                            "synced_changes": len(plan.changes) if plan else 0,
                        },
                        ensure_ascii=False,
                    )
                )
            else:
                msg_key = "cli.app.bound" if created else "cli.app.reused"
                print(
                    i18n.t(
                        msg_key,
                        app_id=app.app_id,
                        tier=app.integration_tier,
                        env_id=app.env_id,
                    )
                )
            return 0

        if ns.command == "relocate":
            app = broker.relocate_app(ns.app_id, ns.new_target)
            print(
                i18n.t(
                    "cli.app.relocated",
                    app_id=app.app_id,
                    root=app.install_root,
                    entry=app.entry_target,
                )
            )
            return 0

        if ns.command == "list":
            apps = broker.registry.list_apps()
            if ns.as_json:
                print(
                    json.dumps(
                        [
                            {
                                "app_id": a.app_id,
                                "env_id": a.env_id,
                                "tier": a.integration_tier,
                                "entry_type": a.entry_type,
                                "entry_target": a.entry_target,
                                "install_root": str(a.install_root),
                            }
                            for a in apps
                        ],
                        ensure_ascii=False,
                    )
                )
            else:
                for a in apps:
                    print(
                        f"{a.app_id}\tTier {a.integration_tier}\tenv={a.env_id}\t"
                        f"{a.install_root / a.entry_target if a.entry_type == 'script' else a.entry_target}"
                    )
            return 0

        if ns.command == "sync":
            if ns.dry_run:
                plan = broker.resolver.plan_transfer(ns.env_id)
            else:
                plan = broker.resolver.apply_transfer(ns.env_id, allow_drift=ns.allow_drift)
            if ns.as_json:
                print(
                    json.dumps(
                        {
                            "env_id": plan.env_id,
                            "dry_run": ns.dry_run,
                            "has_drift": plan.has_drift,
                            "changes": [
                                {
                                    "name": c.name,
                                    "action": c.action,
                                    "old_version": c.old_version,
                                    "new_version": c.new_version,
                                }
                                for c in plan.changes
                            ],
                        },
                        ensure_ascii=False,
                    )
                )
            else:
                if plan.is_noop:
                    print(i18n.t("cli.sync.up_to_date", env_id=plan.env_id))
                else:
                    for c in plan.changes:
                        print(f"[{i18n.t(f'action.{c.action}')}] {c.name}: {c.old_version or '-'} -> {c.new_version or '-'}")
            return 0

        if ns.command == "run":
            forwarded = list(ns.app_args)
            if forwarded and forwarded[0] == "--":
                forwarded = forwarded[1:]
            result = broker.run_app(
                ns.target,
                args=forwarded,
                caller_cwd=Path.cwd(),
                on_stdout=lambda line: sys.stdout.write(line),
                on_stderr=lambda line: sys.stderr.write(line),
            )
            return result.returncode

        if ns.command == "doctor":
            from labenv.core import doctor

            report = doctor.collect_report(broker)
            if ns.export is not None:
                dest = doctor.export_report(report, ns.export)
                print(i18n.t("cli.doctor.exported", path=dest))
            elif ns.as_json:
                print(doctor.render_json(report))
            else:
                print(doctor.render_text(report))
            return 0

        if ns.command == "validate":
            from labenv.core.validator_cli import render_validation_text, validate_target

            vreport = validate_target(ns.target, run_healthcheck=ns.run_healthcheck)
            if ns.as_json:
                print(json.dumps(vreport.to_dict(), ensure_ascii=False))
            else:
                print(render_validation_text(vreport))
                print(
                    i18n.t(
                        "cli.validate.summary",
                        status="OK" if vreport.ok else "FAIL",
                        tier=vreport.integration_tier if vreport.integration_tier is not None else "-",
                        count=len(vreport.issues),
                    )
                )
            return 0 if vreport.ok else 1

        if ns.command == "inspect-host":
            pythons = broker.resolver.inspect_host_pythons()
            if ns.as_json:
                print(
                    json.dumps(
                        [
                            {
                                "key": p.key,
                                "version": p.version,
                                "path": str(p.path),
                                "managed_by_uv": p.is_managed_by_uv,
                            }
                            for p in pythons
                        ],
                        ensure_ascii=False,
                    )
                )
            else:
                for p in pythons:
                    print(f"{p.version}\t{p.path}")
            return 0

        if ns.command == "update":
            if ns.upd_cmd == "check":
                res = broker.updater.check_update(
                    ns.target_type, ns.target_id, github_repo=ns.repo, force=ns.force
                )
                if ns.as_json:
                    print(
                        json.dumps(
                            {
                                "target_type": res.target_type,
                                "target_id": res.target_id,
                                "status": res.status,
                                "current_version": res.current_version,
                                "latest_version": res.latest_version,
                                "has_checksum_source": res.has_checksum_source,
                                "from_cache": res.from_cache,
                                "retry_after_utc": res.retry_after_utc,
                                "message": res.message,
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print(
                        f"[{i18n.t(f'update_status.{res.status}')}] {res.target_type}:{res.target_id} "
                        f"{res.current_version or '-'} -> {res.latest_version or '-'} "
                        f"({res.message})"
                    )
                return 0

            if ns.upd_cmd == "rollback":
                rb = broker.updater.rollback_update(ns.target_type, ns.target_id)
                print(
                    i18n.t(
                        "cli.update.rolled_back",
                        target_type=rb.target_type,
                        target_id=rb.target_id,
                        version=rb.new_version,
                        slot=rb.active_slot,
                    )
                )
                return 0

            if ns.upd_cmd == "prune":
                pruned, deferred, warns = broker.updater.prune_old_slots(
                    ns.target_type, ns.target_id
                )
                print(i18n.t("cli.update.pruned", pruned=len(pruned), deferred=len(deferred)))
                for w in warns:
                    print(i18n.t("cli.warning.prefix", warning=w), file=sys.stderr)
                return 0

        return 1
    except DependencyConflictError as exc:
        print(i18n.t("cli.error.prefix", error=exc), file=sys.stderr)
        if exc.solver_output:
            print(exc.solver_output, file=sys.stderr)
        return 2
    except VersionDriftConfirmationRequired as exc:
        print(i18n.t("cli.error.confirm_required", error=exc), file=sys.stderr)
        return 3
    except LabEnvError as exc:
        print(i18n.t("cli.error.prefix", error=exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
