"""Zero-Qt static and optional runtime contract validator (`labenv validate`).

Designed to be readable by both humans and LLM refactoring agents (`--json`).
Checks:
1. Manifest / pyproject.toml / PEP 723 `[tool.labenv]` validity and inferred Tier.
2. AST check: unguarded top-level third-party imports placed before the
   `--labenv-healthcheck` handler (which would crash with ImportError before
   returning JSON when dependencies are missing).
3. AST check: runtime `pip install` calls not guarded by `LABENV_MANAGED`.
4. AST check: `Path.home()` / `os.path.expanduser("~...")` usage without
   checking `LABENV_APP_DATA_DIR`.
5. Optional `--run-healthcheck`: runs the declared healthcheck command with a
   3-second timeout and verifies stdout is valid JSON with `status`, `app_id`,
   and `version`.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from labenv.core.advisor import _STDLIB_NAMES, _local_module_names, _looks_like_pip_install
from labenv.core.errors import LabEnvError
from labenv.core.manifest import discover_target
from labenv.core.models import DiscoveredManifest

Severity = Literal["PASS", "WARN", "FAIL"]
REQUIRED_HEALTHCHECK_KEYS = ("status", "app_id", "version")


@dataclass(frozen=True)
class ValidationIssue:
    severity: Severity
    code: str
    message: str
    line: int | None = None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.line is not None:
            data["line"] = self.line
        return data


@dataclass(frozen=True)
class ValidationReport:
    target: Path
    ok: bool
    integration_tier: int | None
    app_id: str | None
    version: str | None
    entry_script: Path | None
    has_optional_dependencies: bool
    issues: tuple[ValidationIssue, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "target": str(self.target),
            "ok": self.ok,
            "integration_tier": self.integration_tier,
            "app_id": self.app_id,
            "version": self.version,
            "entry_script": str(self.entry_script) if self.entry_script else None,
            "has_optional_dependencies": self.has_optional_dependencies,
            "issues": [i.to_dict() for i in self.issues],
        }


def _node_mentions_name(node: ast.AST, needle: str) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if needle in child.value:
                return True
    return False


def _find_healthcheck_line(tree: ast.Module, hc_args: tuple[str, ...]) -> int | None:
    needles = list(hc_args) if hc_args else ["--labenv-healthcheck"]
    primary = needles[0] if needles else "--labenv-healthcheck"
    earliest: int | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value == primary or primary in node.value:
                lineno = getattr(node, "lineno", None)
                if isinstance(lineno, int) and (earliest is None or lineno < earliest):
                    earliest = lineno
    return earliest


def _collect_unguarded_pip_and_home(
    tree: ast.Module,
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Walk AST tracking whether we are inside a LABENV_MANAGED conditional branch."""
    pip_hits: list[tuple[int, str]] = []
    home_hits: list[tuple[int, str]] = []

    def _visit(node: ast.AST, guarded_by_managed: bool) -> None:
        if isinstance(node, ast.If):
            cond_has_managed = _node_mentions_name(node.test, "LABENV_MANAGED")
            for stmt in node.body:
                _visit(stmt, guarded_by_managed or cond_has_managed)
            for stmt in node.orelse:
                _visit(stmt, guarded_by_managed or cond_has_managed)
            return

        if isinstance(node, ast.Call):
            if not guarded_by_managed:
                pip_hit = _looks_like_pip_install(node)
                if pip_hit:
                    pip_hits.append((getattr(node, "lineno", 0), pip_hit))

            if isinstance(node.func, ast.Attribute):
                if (
                    node.func.attr == "home"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "Path"
                ):
                    home_hits.append((getattr(node, "lineno", 0), "Path.home()"))
                elif node.func.attr == "expanduser" and node.args:
                    first = node.args[0]
                    if (
                        isinstance(first, ast.Constant)
                        and isinstance(first.value, str)
                        and first.value.startswith("~")
                    ):
                        home_hits.append(
                            (getattr(node, "lineno", 0), f"expanduser({first.value!r})")
                        )

        for child in ast.iter_child_nodes(node):
            _visit(child, guarded_by_managed)

    _visit(tree, False)
    return pip_hits, home_hits


def _is_top_level_third_party_import(
    stmt: ast.stmt, local_mods: set[str]
) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            top = alias.name.split(".", 1)[0]
            if top and top not in _STDLIB_NAMES and top not in local_mods:
                found.append((stmt.lineno, top))
    elif isinstance(stmt, ast.ImportFrom):
        if stmt.level == 0 and stmt.module:
            top = stmt.module.split(".", 1)[0]
            if top and top not in _STDLIB_NAMES and top not in local_mods:
                found.append((stmt.lineno, top))
    return found


def _analyze_entry_ast(
    script_path: Path,
    manifest: DiscoveredManifest,
    issues: list[ValidationIssue],
) -> None:
    try:
        source = script_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="entry_unreadable",
                message=f"Could not read entry script '{script_path}': {exc}",
            )
        )
        return

    try:
        tree = ast.parse(source, filename=str(script_path))
    except SyntaxError as exc:
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="syntax_error",
                message=f"Syntax error in '{script_path.name}': {exc.msg}",
                line=exc.lineno,
            )
        )
        return

    local_mods = _local_module_names(script_path, manifest.install_root)
    hc_line = _find_healthcheck_line(tree, manifest.healthcheck_args)

    if hc_line is not None:
        for stmt in tree.body:
            if stmt.lineno >= hc_line:
                break
            # Skip imports guarded inside try/except or TYPE_CHECKING blocks.
            if isinstance(stmt, ast.Try):
                continue
            if isinstance(stmt, ast.If) and _node_mentions_name(stmt.test, "TYPE_CHECKING"):
                continue
            for lineno, mod_name in _is_top_level_third_party_import(stmt, local_mods):
                issues.append(
                    ValidationIssue(
                        severity="FAIL",
                        code="import_before_healthcheck",
                        line=lineno,
                        message=(
                            f"Top-level third-party import '{mod_name}' appears on line {lineno} "
                            f"before healthcheck handler (line {hc_line}). Move it below the "
                            f"'--labenv-healthcheck' branch so missing dependencies cannot crash "
                            f"the healthcheck before JSON is emitted."
                        ),
                    )
                )
    elif manifest.healthcheck_args:
        issues.append(
            ValidationIssue(
                severity="WARN",
                code="healthcheck_handler_not_detected",
                message=(
                    f"Manifest declares healthcheck args {list(manifest.healthcheck_args)}, "
                    f"but '{script_path.name}' does not appear to handle them directly."
                ),
            )
        )

    pip_hits, home_hits = _collect_unguarded_pip_and_home(tree)
    for lineno, detail in pip_hits:
        issues.append(
            ValidationIssue(
                severity="WARN",
                code="unguarded_pip_install",
                line=lineno,
                message=(
                    f"Runtime pip install detected ({detail}) without a 'LABENV_MANAGED' guard."
                ),
            )
        )

    uses_app_data_dir = "LABENV_APP_DATA_DIR" in source
    if home_hits and not uses_app_data_dir:
        for lineno, detail in home_hits:
            issues.append(
                ValidationIssue(
                    severity="WARN",
                    code="hardcoded_home_path",
                    line=lineno,
                    message=(
                        f"Uses {detail} without checking 'LABENV_APP_DATA_DIR' for isolated "
                        f"data storage."
                    ),
                )
            )


def _run_healthcheck_probe(
    script_path: Path,
    manifest: DiscoveredManifest,
    *,
    python_executable: str | None,
    timeout_seconds: float,
    issues: list[ValidationIssue],
) -> None:
    hc_args = manifest.healthcheck_args or ("--labenv-healthcheck",)
    py_exe = python_executable or sys.executable
    with tempfile.TemporaryDirectory(prefix="labenv-validate-") as tmp_dir:
        env = dict(os.environ)
        env["LABENV_MANAGED"] = "1"
        env["LABENV_APP_DATA_DIR"] = tmp_dir
        env["PYTHONUTF8"] = "1"
        if manifest.app_id:
            env["LABENV_APP_ID"] = manifest.app_id
        try:
            proc = subprocess.run(
                [py_exe, str(script_path), *hc_args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                env=env,
                cwd=str(manifest.install_root),
            )
        except subprocess.TimeoutExpired:
            issues.append(
                ValidationIssue(
                    severity="FAIL",
                    code="healthcheck_timeout",
                    message=(
                        f"Healthcheck timed out after {timeout_seconds:.1f}s "
                        f"({' '.join(hc_args)})."
                    ),
                )
            )
            return
        except OSError as exc:
            issues.append(
                ValidationIssue(
                    severity="FAIL",
                    code="healthcheck_exec_failed",
                    message=f"Could not execute healthcheck: {exc}",
                )
            )
            return

    if proc.returncode != 0:
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="healthcheck_nonzero_exit",
                message=(
                    f"Healthcheck exited with code {proc.returncode}. "
                    f"stderr={proc.stderr.strip()[:240]}"
                ),
            )
        )
        return

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="healthcheck_invalid_json",
                message=f"Healthcheck stdout is not valid JSON: {exc}",
            )
        )
        return

    if not isinstance(payload, dict):
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="healthcheck_invalid_json",
                message="Healthcheck stdout JSON must be an object.",
            )
        )
        return

    missing = [k for k in REQUIRED_HEALTHCHECK_KEYS if not payload.get(k)]
    if missing:
        issues.append(
            ValidationIssue(
                severity="FAIL",
                code="healthcheck_missing_keys",
                message=f"Healthcheck JSON is missing required field(s): {', '.join(missing)}.",
            )
        )
        return

    issues.append(
        ValidationIssue(
            severity="PASS",
            code="healthcheck_ok",
            message=(
                f"Healthcheck returned valid JSON: status={payload['status']}, "
                f"app_id={payload['app_id']}, version={payload['version']}."
            ),
        )
    )


def validate_target(
    target_path: Path | str,
    *,
    run_healthcheck: bool = False,
    python_executable: str | None = None,
    timeout_seconds: float = 3.0,
) -> ValidationReport:
    """Validate a LabEnv micro-app target (single .py file or project directory)."""
    target = Path(target_path)
    issues: list[ValidationIssue] = []

    try:
        manifest = discover_target(target)
    except LabEnvError as exc:
        issues.append(
            ValidationIssue(severity="FAIL", code="manifest_invalid", message=str(exc))
        )
        return ValidationReport(
            target=target,
            ok=False,
            integration_tier=None,
            app_id=None,
            version=None,
            entry_script=None,
            has_optional_dependencies=False,
            issues=tuple(issues),
        )

    issues.append(
        ValidationIssue(
            severity="PASS",
            code="manifest_valid",
            message=(
                f"Discovered Tier {manifest.integration_tier} "
                f"(entry={manifest.entry_type}:{manifest.entry_target}, "
                f"deps={len(manifest.dependencies)})."
            ),
        )
    )

    entry_script: Path | None = None
    if manifest.entry_type == "script":
        candidate = manifest.install_root / manifest.entry_target
        if candidate.is_file():
            entry_script = candidate
            _analyze_entry_ast(entry_script, manifest, issues)
        else:
            issues.append(
                ValidationIssue(
                    severity="FAIL",
                    code="entry_missing",
                    message=f"Declared entry script '{candidate}' does not exist.",
                )
            )

    if run_healthcheck:
        if entry_script is None:
            issues.append(
                ValidationIssue(
                    severity="FAIL",
                    code="healthcheck_no_entry_script",
                    message="Cannot run --run-healthcheck without a resolved entry script.",
                )
            )
        else:
            _run_healthcheck_probe(
                entry_script,
                manifest,
                python_executable=python_executable,
                timeout_seconds=timeout_seconds,
                issues=issues,
            )

    ok = all(issue.severity != "FAIL" for issue in issues)
    return ValidationReport(
        target=target,
        ok=ok,
        integration_tier=manifest.integration_tier,
        app_id=manifest.app_id,
        version=manifest.version,
        entry_script=entry_script,
        has_optional_dependencies=bool(manifest.optional_dependencies),
        issues=tuple(issues),
    )


def render_validation_text(report: ValidationReport) -> str:
    """Format a ValidationReport as concise plain text (no Emoji)."""
    status = "OK" if report.ok else "FAIL"
    tier_str = f"Tier {report.integration_tier}" if report.integration_tier is not None else "-"
    lines = [
        f"LabEnv Validate [{status}] {report.target} ({tier_str}, app_id={report.app_id or '-'}, version={report.version or '-'})"
    ]
    for issue in report.issues:
        loc = f" (line {issue.line})" if issue.line is not None else ""
        lines.append(f"  [{issue.severity}] {issue.code}{loc}: {issue.message}")
    return "\n".join(lines)
