"""AST-based static script analyzer and non-invasive standardization advisor.

Zero LLM, zero fragile regex-only parsing, zero Qt imports.
- Extracts third-party imports using Python's stdlib `ast` module.
- Maps well-known import names to canonical PyPI package names.
- Detects common anti-patterns (`pip install` via subprocess/os.system, hardcoded
  `sys.path.append`/`insert`) as plain hints — never modifies business logic.
- Builds previewable unified-diff proposals for:
  * Option A (recommended, zero code edits): sibling `labenv.manifest.json`.
  * Option B (portable single file): PEP 723 `# /// script` header preserving
    shebang (`#!`) and encoding comment (`# -*- coding: ... -*-`), creating a
    `.bak` backup before writing.
- Never writes any file without `user_confirmed=True` and never embeds secret
  `env_group_key` values.
"""

from __future__ import annotations

import ast
import difflib
import json
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Sequence

from labenv.core.config import atomic_write_text
from labenv.core.errors import ConsentRequiredError, ValidationError
from labenv.core.manifest import MANIFEST_FILENAME, PEP723_REGEX
from labenv.core.validators import validate_kebab_id

ProposalOption = Literal["manifest_json", "pep723_inline"]

IMPORT_TO_PYPI: dict[str, str] = {
    "cv2": "opencv-python",
    "PIL": "Pillow",
    "sklearn": "scikit-learn",
    "yaml": "PyYAML",
    "bs4": "beautifulsoup4",
    "serial": "pyserial",
    "skimage": "scikit-image",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "Crypto": "pycryptodome",
    "usb": "pyusb",
    "fitz": "PyMuPDF",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "PySide6": "PySide6-Essentials",
    "git": "GitPython",
    "Bio": "biopython",
    "zmq": "pyzmq",
    "win32api": "pywin32",
    "win32com": "pywin32",
    "win32con": "pywin32",
    "win32gui": "pywin32",
    "wx": "wxPython",
    "OpenSSL": "pyOpenSSL",
    "magic": "python-magic",
    "jose": "python-jose",
    "jwt": "PyJWT",
    "google": "google-api-python-client",
    "mpl_toolkits": "matplotlib",
    "attr": "attrs",
    "socks": "PySocks",
    "pytest": "pytest",
    "lxml": "lxml",
    "openpyxl": "openpyxl",
    "pandas": "pandas",
    "numpy": "numpy",
    "scipy": "scipy",
    "matplotlib": "matplotlib",
    "requests": "requests",
    "httpx": "httpx",
    "flask": "Flask",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "pydantic": "pydantic",
    "rich": "rich",
    "click": "click",
    "typer": "typer",
    "tqdm": "tqdm",
    "h5py": "h5py",
    "tables": "tables",
    "numba": "numba",
    "torch": "torch",
    "tensorflow": "tensorflow",
    "polars": "polars",
    "seaborn": "seaborn",
    "plotly": "plotly",
    "pyqtgraph": "pyqtgraph",
    "pyvisa": "PyVISA",
    "nidaqmx": "nidaqmx",
}

_ENCODING_COOKIE_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)")
_STDLIB_NAMES: frozenset[str] = frozenset(getattr(sys, "stdlib_module_names", ())) | frozenset(
    {"builtins", "__future__", "__main__"}
)


@dataclass(frozen=True)
class AdvisorWarning:
    code: Literal["inline_pip_install", "sys_path_hack"]
    line: int
    detail: str


@dataclass(frozen=True)
class ScriptAnalysis:
    script_path: Path
    third_party_imports: tuple[str, ...]
    inferred_packages: tuple[str, ...]
    warnings: tuple[AdvisorWarning, ...]
    has_pep723: bool = False
    parse_error: str | None = None


@dataclass(frozen=True)
class StandardizationProposal:
    option: ProposalOption
    target_path: Path
    new_content: str
    unified_diff: str
    creates_backup: bool


def _local_module_names(script_path: Path, project_root: Path | None) -> set[str]:
    names: set[str] = {script_path.stem}
    search_dirs = [script_path.parent]
    if project_root is not None and project_root != script_path.parent:
        search_dirs.append(project_root)
    for d in search_dirs:
        if not d.is_dir():
            continue
        try:
            for item in d.iterdir():
                if item.is_file() and item.suffix.lower() == ".py":
                    names.add(item.stem)
                elif item.is_dir() and (item / "__init__.py").is_file():
                    names.add(item.name)
        except OSError:
            continue
    return names


def _const_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _looks_like_pip_install(call: ast.Call) -> str | None:
    func_name = ""
    if isinstance(call.func, ast.Attribute):
        owner = call.func.value.id if isinstance(call.func.value, ast.Name) else ""
        func_name = f"{owner}.{call.func.attr}" if owner else call.func.attr
    elif isinstance(call.func, ast.Name):
        func_name = call.func.id

    if func_name in {"pip.main"}:
        return "pip.main(...)"

    if func_name in {
        "os.system",
        "os.popen",
        "subprocess.run",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "subprocess.Popen",
        "run",
        "call",
        "check_call",
        "check_output",
        "Popen",
    }:
        if not call.args:
            return None
        first = call.args[0]
        cmd_text = _const_str(first)
        if cmd_text is not None:
            if re.search(r"\bpip3?\s+install\b", cmd_text, re.IGNORECASE) or re.search(
                r"-m\s+pip\s+install\b", cmd_text, re.IGNORECASE
            ):
                return f"{func_name}({cmd_text[:60]})"
        elif isinstance(first, (ast.List, ast.Tuple)):
            parts = [_const_str(el) or "" for el in first.elts]
            joined = " ".join(p for p in parts if p)
            if re.search(r"\bpip3?\b.*\binstall\b", joined, re.IGNORECASE):
                return f"{func_name}([{joined[:60]}])"
    return None


def _looks_like_sys_path_hack(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute) and call.func.attr in {"append", "insert", "extend"}:
        val = call.func.value
        if (
            isinstance(val, ast.Attribute)
            and val.attr == "path"
            and isinstance(val.value, ast.Name)
            and val.value.id == "sys"
        ):
            return f"sys.path.{call.func.attr}(...)"
    return None


def analyze_script(
    script_path: Path | str,
    *,
    project_root: Path | None = None,
) -> ScriptAnalysis:
    """Parse a Python script via stdlib `ast` to infer third-party packages and warn on anti-patterns."""
    path = Path(script_path)
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return ScriptAnalysis(
            script_path=path,
            third_party_imports=(),
            inferred_packages=(),
            warnings=(),
            parse_error=str(exc),
        )

    has_pep723 = any(m.group("type") == "script" for m in PEP723_REGEX.finditer(source))

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return ScriptAnalysis(
            script_path=path,
            third_party_imports=(),
            inferred_packages=(),
            warnings=(),
            has_pep723=has_pep723,
            parse_error=f"SyntaxError line {exc.lineno}: {exc.msg}",
        )

    local_mods = _local_module_names(path, project_root)
    imports: set[str] = set()
    warnings: list[AdvisorWarning] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top and top not in _STDLIB_NAMES and top not in local_mods:
                    imports.add(top)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                top = node.module.split(".", 1)[0]
                if top and top not in _STDLIB_NAMES and top not in local_mods:
                    imports.add(top)
        elif isinstance(node, ast.Call):
            pip_hit = _looks_like_pip_install(node)
            if pip_hit:
                warnings.append(
                    AdvisorWarning(
                        code="inline_pip_install",
                        line=getattr(node, "lineno", 0),
                        detail=pip_hit,
                    )
                )
            path_hit = _looks_like_sys_path_hack(node)
            if path_hit:
                warnings.append(
                    AdvisorWarning(
                        code="sys_path_hack",
                        line=getattr(node, "lineno", 0),
                        detail=path_hit,
                    )
                )

    sorted_imports = sorted(imports, key=str.lower)
    seen_pkgs: dict[str, str] = {}
    for mod in sorted_imports:
        pkg = IMPORT_TO_PYPI.get(mod, mod)
        seen_pkgs.setdefault(pkg.lower(), pkg)

    warnings.sort(key=lambda w: (w.line, w.code))
    return ScriptAnalysis(
        script_path=path,
        third_party_imports=tuple(sorted_imports),
        inferred_packages=tuple(seen_pkgs.values()),
        warnings=tuple(warnings),
        has_pep723=has_pep723,
    )


def _unified_diff(old_text: str, new_text: str, label: str) -> str:
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
        )
    )


def build_manifest_proposal(
    script_path: Path | str,
    *,
    app_id: str,
    display_name: str | None = None,
    dependencies: Sequence[str] = (),
    env_group: str | None = None,
    version: str = "0.1.0",
) -> StandardizationProposal:
    """Option A (Recommended, zero code edits): generate sibling labenv.manifest.json."""
    script = Path(script_path)
    validated_id = validate_kebab_id(app_id, field_name="app_id")
    manifest_path = script.parent / MANIFEST_FILENAME
    payload: dict = {
        "schema_version": 1,
        "app_id": validated_id,
        "display_name": (display_name or script.stem).strip() or validated_id,
        "version": version,
        "entry": {
            "type": "script",
            "target": script.name,
            "cwd_policy": "caller",
        },
        "dependencies": list(dependencies),
    }
    if env_group:
        # Never write env_group_key into manifest files!
        payload["env_group"] = validate_kebab_id(env_group, field_name="env_group")
    new_content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    old_content = manifest_path.read_text(encoding="utf-8", errors="replace") if manifest_path.is_file() else ""
    return StandardizationProposal(
        option="manifest_json",
        target_path=manifest_path,
        new_content=new_content,
        unified_diff=_unified_diff(old_content, new_content, MANIFEST_FILENAME),
        creates_backup=False,
    )


def build_pep723_proposal(
    script_path: Path | str,
    *,
    dependencies: Sequence[str] = (),
    requires_python: str = ">=3.12",
    env_group: str | None = None,
) -> StandardizationProposal:
    """Option B (Portable single file): insert PEP 723 block preserving shebang & encoding cookie."""
    script = Path(script_path)
    old_content = script.read_text(encoding="utf-8", errors="replace")
    newline = "\r\n" if "\r\n" in old_content else "\n"

    block_lines = [
        "# /// script",
        f'# requires-python = "{requires_python}"',
        "# dependencies = [",
    ]
    for dep in dependencies:
        escaped = dep.replace("\\", "\\\\").replace('"', '\\"')
        block_lines.append(f'#   "{escaped}",')
    block_lines.append("# ]")
    if env_group:
        # Never embed env_group_key into source files!
        validated_grp = validate_kebab_id(env_group, field_name="env_group")
        block_lines.append("# [tool.labenv]")
        block_lines.append(f'# env_group = "{validated_grp}"')
    block_lines.append("# ///")
    block = newline.join(block_lines) + newline

    existing_match = next(
        (m for m in PEP723_REGEX.finditer(old_content) if m.group("type") == "script"),
        None,
    )
    if existing_match is not None:
        start, end = existing_match.span()
        new_content = old_content[:start] + block + old_content[end:]
    else:
        lines = old_content.splitlines(keepends=True)
        insert_idx = 0
        if lines and lines[0].startswith("#!"):
            insert_idx = 1
        if insert_idx < len(lines) and _ENCODING_COOKIE_RE.match(lines[insert_idx]):
            insert_idx += 1
        prefix = "".join(lines[:insert_idx])
        suffix = "".join(lines[insert_idx:])
        sep = "" if (not suffix or suffix.startswith(("\n", "\r\n"))) else newline
        new_content = prefix + block + sep + suffix

    return StandardizationProposal(
        option="pep723_inline",
        target_path=script,
        new_content=new_content,
        unified_diff=_unified_diff(old_content, new_content, script.name),
        creates_backup=True,
    )


def apply_standardization_proposal(
    proposal: StandardizationProposal,
    *,
    user_confirmed: bool,
    overwrite_manifest: bool = False,
) -> Path:
    """Apply a previewed standardization proposal only after explicit user consent."""
    if not user_confirmed:
        raise ConsentRequiredError(
            "Explicit user confirmation is required before writing standardization files."
        )
    target = proposal.target_path
    if proposal.option == "manifest_json" and target.exists() and not overwrite_manifest:
        raise ValidationError(
            f"'{target}' already exists. Enable overwrite to replace it."
        )
    if proposal.creates_backup and target.is_file():
        backup_path = target.with_name(target.name + ".bak")
        shutil.copy2(target, backup_path)
    atomic_write_text(target, proposal.new_content)
    return target
