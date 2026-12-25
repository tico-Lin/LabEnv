"""Multi-tier micro-app and extension discovery (Tiers 1, 2, and 3).

Supports:
- Tier 1 (Minimum): Zero-modification standalone single-file .py scripts (with optional
  PEP 723 inline script metadata) or bare project folders with requirements.txt.
- Tier 2 (Recommended): labenv.manifest.json or pyproject.toml [tool.labenv] with
  kebab-case app_id, SemVer, PEP 508 dependencies, and cwd_policy.
- Tier 3 (Optimal): Tier 2 plus declared --labenv-healthcheck contract (and checksums.txt
  on GitHub Releases).
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from labenv.core.errors import ValidationError
from labenv.core.models import (
    ClaimSource,
    CwdPolicy,
    DiscoveredExtension,
    DiscoveredManifest,
    EntryType,
)
from labenv.core.paths import canonicalize_path
from labenv.core.validators import (
    parse_requirement_spec,
    validate_github_repo,
    validate_kebab_id,
    validate_semver,
)

MANIFEST_FILENAME = "labenv.manifest.json"
EXTENSION_MANIFEST_FILENAME = "labenv.ext.json"

# PEP 723 inline script metadata block regex per official specification.
PEP723_REGEX = re.compile(
    r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$"
)


def _validate_optional_group(
    raw_group: object, raw_key: object
) -> tuple[str | None, str | None]:
    env_group = (
        validate_kebab_id(str(raw_group), field_name="env_group")
        if raw_group is not None and str(raw_group).strip()
        else None
    )
    env_group_key = (
        str(raw_key)
        if raw_key is not None and str(raw_key) != ""
        else None
    )
    return env_group, env_group_key


def parse_pep723_metadata(
    script_path: Path,
) -> tuple[str | None, list[str], str | None, str | None]:
    """Extract (requires_python, dependencies, env_group, env_group_key) from PEP 723 metadata."""
    text = script_path.read_text(encoding="utf-8", errors="replace")
    matches = [m for m in PEP723_REGEX.finditer(text) if m.group("type") == "script"]
    if not matches:
        return None, [], None, None
    if len(matches) > 1:
        raise ValidationError(f"Multiple PEP 723 '# /// script' blocks found in '{script_path}'.")

    lines = []
    for line in matches[0].group("content").splitlines(keepends=True):
        if line.startswith("# "):
            lines.append(line[2:])
        elif line.startswith("#"):
            lines.append(line[1:])
        else:
            lines.append(line)

    data = tomllib.loads("".join(lines))
    requires_py = data.get("requires-python")
    raw_deps = data.get("dependencies", [])
    if not isinstance(raw_deps, list):
        raise ValidationError(f"PEP 723 dependencies in '{script_path}' must be a list.")
    deps = [parse_requirement_spec(str(item))[1] for item in raw_deps]
    tool_cfg = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    labenv_cfg = tool_cfg.get("labenv", {}) if isinstance(tool_cfg.get("labenv"), dict) else {}
    env_group, env_group_key = _validate_optional_group(
        labenv_cfg.get("env_group"), labenv_cfg.get("env_group_key")
    )
    return (str(requires_py) if requires_py else None), deps, env_group, env_group_key


def parse_pep723_script(script_path: Path) -> tuple[str | None, list[str]]:
    """Extract (requires_python, dependencies) from PEP 723 inline metadata if present."""
    req_py, deps, _grp, _key = parse_pep723_metadata(script_path)
    return req_py, deps


def parse_requirements_txt(req_file: Path, *, _visited: set[Path] | None = None) -> list[str]:
    """Parse requirements.txt with -r recursion and cycle guard, returning valid PEP 508 specs."""
    resolved = canonicalize_path(req_file)
    visited = set() if _visited is None else _visited
    if resolved in visited:
        return []
    visited.add(resolved)

    specs: list[str] = []
    for raw_line in resolved.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Strip inline comments preceded by whitespace.
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if line.startswith(("-r ", "--requirement ")):
            nested_rel = line.split(None, 1)[1].strip()
            nested_path = resolved.parent / nested_rel
            if nested_path.is_file():
                specs.extend(parse_requirements_txt(nested_path, _visited=visited))
            continue
        if line.startswith(("-", "--")):
            # Skip pip options such as --index-url or --extra-index-url during spec extraction.
            continue
        specs.append(parse_requirement_spec(line)[1])
    return specs


def _parse_manifest_json(manifest_path: Path) -> DiscoveredManifest:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValidationError(f"'{manifest_path}' must contain a JSON object.")

    schema_ver = raw.get("schema_version", 1)
    if schema_ver != 1:
        raise ValidationError(f"Unsupported manifest schema_version: {schema_ver}")

    app_id = validate_kebab_id(raw.get("app_id", ""), field_name="app_id")
    version = validate_semver(raw.get("version"))
    github_repo = validate_github_repo(raw.get("github_repo"))

    entry = raw.get("entry")
    if not isinstance(entry, dict):
        raise ValidationError(f"'{manifest_path}' requires an 'entry' object.")
    entry_type: EntryType = entry.get("type", "script")
    if entry_type not in ("script", "module", "console_script"):
        raise ValidationError(f"Invalid entry.type '{entry_type}' in '{manifest_path}'.")
    entry_target = str(entry.get("target", "")).strip()
    if not entry_target:
        raise ValidationError(f"Missing entry.target in '{manifest_path}'.")

    cwd_policy: CwdPolicy = entry.get("cwd_policy", "caller")
    if cwd_policy not in ("caller", "app_root"):
        raise ValidationError(f"Invalid entry.cwd_policy '{cwd_policy}' in '{manifest_path}'.")

    raw_deps = raw.get("dependencies", [])
    if not isinstance(raw_deps, list):
        raise ValidationError(f"'dependencies' in '{manifest_path}' must be a list.")
    deps = tuple(parse_requirement_spec(str(d))[1] for d in raw_deps)

    preserve = tuple(str(p) for p in raw.get("preserve_paths", []))

    hc_args: tuple[str, ...] = ()
    hc_block = raw.get("healthcheck")
    if isinstance(hc_block, dict) and hc_block.get("args"):
        hc_args = tuple(str(a) for a in hc_block["args"])

    env_group, env_group_key = _validate_optional_group(
        raw.get("env_group"), raw.get("env_group_key")
    )

    # Tier 3 (Optimal) requires explicit healthcheck contract in addition to Tier 2.
    tier = 3 if (hc_args and version and github_repo) else 2

    return DiscoveredManifest(
        install_root=canonicalize_path(manifest_path.parent),
        is_single_file=False,
        entry_type=entry_type,
        entry_target=entry_target,
        integration_tier=tier,
        app_id=app_id,
        display_name=str(raw.get("display_name") or app_id).strip(),
        version=version,
        requires_python=raw.get("requires_python"),
        cwd_policy=cwd_policy,
        dependencies=deps,
        dependency_source="manifest",
        github_repo=github_repo,
        preserve_paths=preserve,
        healthcheck_args=hc_args,
        extension_api_version=raw.get("extension_api_version"),
        env_group=env_group,
        env_group_key=env_group_key,
    )


def _parse_pyproject_toml(pyproject_path: Path) -> DiscoveredManifest | None:
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    labenv_cfg = tool.get("labenv") if isinstance(tool.get("labenv"), dict) else None

    raw_deps = project.get("dependencies", [])
    deps = tuple(parse_requirement_spec(str(d))[1] for d in raw_deps) if isinstance(raw_deps, list) else ()
    version = validate_semver(project.get("version")) if project.get("version") else None
    requires_python = project.get("requires-python")

    if labenv_cfg is not None:
        app_id = validate_kebab_id(labenv_cfg.get("app_id", ""), field_name="app_id")
        entry_type: EntryType = labenv_cfg.get("entry_type", "module")
        if entry_type not in ("script", "module", "console_script"):
            raise ValidationError(f"Invalid tool.labenv.entry_type '{entry_type}'.")
        entry_target = str(labenv_cfg.get("entry_target", "")).strip()
        if not entry_target:
            raise ValidationError(f"Missing tool.labenv.entry_target in '{pyproject_path}'.")
        cwd_policy: CwdPolicy = labenv_cfg.get("cwd_policy", "caller")
        if cwd_policy not in ("caller", "app_root"):
            raise ValidationError(f"Invalid tool.labenv.cwd_policy '{cwd_policy}'.")

        github_repo = validate_github_repo(labenv_cfg.get("github_repo"))
        preserve = tuple(str(p) for p in labenv_cfg.get("preserve_paths", []))
        hc_args = tuple(str(a) for a in labenv_cfg.get("healthcheck_args", []))
        env_group, env_group_key = _validate_optional_group(
            labenv_cfg.get("env_group"), labenv_cfg.get("env_group_key")
        )
        tier = 3 if (hc_args and version and github_repo) else 2

        return DiscoveredManifest(
            install_root=canonicalize_path(pyproject_path.parent),
            is_single_file=False,
            entry_type=entry_type,
            entry_target=entry_target,
            integration_tier=tier,
            app_id=app_id,
            display_name=str(labenv_cfg.get("display_name") or project.get("name") or app_id).strip(),
            version=version,
            requires_python=requires_python,
            cwd_policy=cwd_policy,
            dependencies=deps,
            dependency_source="pyproject",
            github_repo=github_repo,
            preserve_paths=preserve,
            healthcheck_args=hc_args,
            extension_api_version=labenv_cfg.get("extension_api_version"),
            env_group=env_group,
            env_group_key=env_group_key,
        )

    # Plain pyproject.toml without [tool.labenv] -> Tier 1 directory discovery.
    root = canonicalize_path(pyproject_path.parent)
    entry_type_t1, entry_target_t1 = _infer_directory_entry(root)
    if entry_target_t1 is None:
        return None
    return DiscoveredManifest(
        install_root=root,
        is_single_file=False,
        entry_type=entry_type_t1,
        entry_target=entry_target_t1,
        integration_tier=1,
        app_id=None,
        display_name=str(project.get("name") or root.name),
        version=version,
        requires_python=requires_python,
        cwd_policy="caller",
        dependencies=deps,
        dependency_source="pyproject" if deps else "manual",
    )


def _infer_directory_entry(directory: Path) -> tuple[EntryType, str | None]:
    if (directory / "__main__.py").is_file():
        return "script", "__main__.py"
    for candidate in ("main.py", "app.py", "run.py"):
        if (directory / candidate).is_file():
            return "script", candidate
    py_files = sorted(p.name for p in directory.glob("*.py") if p.is_file())
    if len(py_files) == 1:
        return "script", py_files[0]
    return "script", None


def discover_target(target_path: Path | str) -> DiscoveredManifest:
    """Discover a micro-app target (single .py file or project directory).

    Precedence:
    1. If target is a single .py file:
       - Bind directly as Tier 1 zero-modification single-file script (with PEP 723
         inline dependency extraction if present). Never requires modifying the script.
    2. If target is a directory:
       - labenv.manifest.json (Tier 2/3)
       - pyproject.toml [tool.labenv] (Tier 2/3)
       - pyproject.toml [project] (Tier 1)
       - Fallback directory with requirements.txt + inferred entrypoint (Tier 1)
    """
    canonical = canonicalize_path(target_path)
    if not canonical.exists():
        raise ValidationError(f"Target path '{canonical}' does not exist.")

    if canonical.is_file():
        if canonical.suffix.lower() != ".py":
            raise ValidationError(
                f"Single-file target '{canonical}' must be a Python (.py) script."
            )
        req_py, pep723_deps, env_group, env_group_key = parse_pep723_metadata(canonical)
        source: ClaimSource = "pep723" if pep723_deps else "manual"
        return DiscoveredManifest(
            install_root=canonical.parent,
            is_single_file=True,
            entry_type="script",
            entry_target=canonical.name,
            integration_tier=1,
            app_id=None,
            display_name=canonical.stem,
            requires_python=req_py,
            cwd_policy="caller",
            dependencies=tuple(pep723_deps),
            dependency_source=source,
            env_group=env_group,
            env_group_key=env_group_key,
        )

    # Directory target.
    manifest_file = canonical / MANIFEST_FILENAME
    if manifest_file.is_file():
        return _parse_manifest_json(manifest_file)

    pyproject_file = canonical / "pyproject.toml"
    if pyproject_file.is_file():
        parsed = _parse_pyproject_toml(pyproject_file)
        if parsed is not None:
            return parsed

    entry_type, entry_target = _infer_directory_entry(canonical)
    if entry_target is None:
        raise ValidationError(
            f"Could not infer Python entrypoint in '{canonical}'. "
            f"Add '{MANIFEST_FILENAME}', point directly to a .py script, or include main.py."
        )

    req_file = canonical / "requirements.txt"
    deps: tuple[str, ...] = ()
    dep_source: ClaimSource = "manual"
    env_group: str | None = None
    env_group_key: str | None = None
    if req_file.is_file():
        deps = tuple(parse_requirements_txt(req_file))
        dep_source = "requirements_txt" if deps else "manual"
    else:
        entry_file = canonical / entry_target
        if entry_file.is_file():
            _, pep723_deps, env_group, env_group_key = parse_pep723_metadata(entry_file)
            if pep723_deps:
                deps = tuple(pep723_deps)
                dep_source = "pep723"

    return DiscoveredManifest(
        install_root=canonical,
        is_single_file=False,
        entry_type=entry_type,
        entry_target=entry_target,
        integration_tier=1,
        app_id=None,
        display_name=canonical.name,
        cwd_policy="caller",
        dependencies=deps,
        dependency_source=dep_source,
        env_group=env_group,
        env_group_key=env_group_key,
    )


def discover_extension(ext_dir: Path | str) -> DiscoveredExtension:
    """Parse labenv.ext.json from an extension directory."""
    canonical = canonicalize_path(ext_dir)
    manifest_path = canonical / EXTENSION_MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise ValidationError(
            f"Extension directory '{canonical}' is missing '{EXTENSION_MANIFEST_FILENAME}'."
        )
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValidationError(f"'{manifest_path}' must contain a JSON object.")

    ext_id = validate_kebab_id(raw.get("ext_id", ""), field_name="ext_id")
    parent_raw = raw.get("parent_app_id")
    parent_app_id = (
        validate_kebab_id(parent_raw, field_name="parent_app_id")
        if parent_raw is not None
        else None
    )
    entry_target = str(raw.get("entry_target", "")).strip()
    if not entry_target:
        raise ValidationError(f"Missing 'entry_target' in '{manifest_path}'.")

    raw_deps = raw.get("dependencies", [])
    if not isinstance(raw_deps, list):
        raise ValidationError(f"'dependencies' in '{manifest_path}' must be a list.")
    deps = tuple(parse_requirement_spec(str(d))[1] for d in raw_deps)

    return DiscoveredExtension(
        ext_id=ext_id,
        parent_app_id=parent_app_id,
        display_name=str(raw.get("display_name") or ext_id).strip(),
        install_root=canonical,
        entry_target=entry_target,
        version=validate_semver(raw.get("version")),
        compatible_parent_version=raw.get("compatible_parent_version"),
        dependencies=deps,
        github_repo=validate_github_repo(raw.get("github_repo")),
    )
