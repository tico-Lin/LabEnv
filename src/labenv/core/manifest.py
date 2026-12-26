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
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class Pep723Metadata:
    """Full parsed PEP 723 inline script metadata including optional [tool.labenv]."""

    requires_python: str | None = None
    dependencies: tuple[str, ...] = ()
    optional_dependencies: dict[str, tuple[str, ...]] = field(default_factory=dict)
    schema_version: int | None = None
    app_id: str | None = None
    display_name: str | None = None
    version: str | None = None
    cwd_policy: CwdPolicy | None = None
    github_repo: str | None = None
    preserve_paths: tuple[str, ...] = ()
    healthcheck_args: tuple[str, ...] = ()
    extension_api_version: str | None = None
    env_group: str | None = None
    env_group_key: str | None = None
    has_tool_labenv: bool = False
    has_pep723_block: bool = False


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


def _parse_optional_dependencies(
    raw_opt: object, source_path: Path
) -> dict[str, tuple[str, ...]]:
    """Parse optional_dependencies as either dict[str, list[str]] or list[str]."""
    if raw_opt is None:
        return {}
    if isinstance(raw_opt, list):
        specs = tuple(parse_requirement_spec(str(item))[1] for item in raw_opt)
        return {"default": specs} if specs else {}
    if isinstance(raw_opt, dict):
        result: dict[str, tuple[str, ...]] = {}
        for key, items in raw_opt.items():
            group_name = re.sub(r"[-_.]+", "-", str(key).strip().lower()).strip("-")
            if not group_name:
                raise ValidationError(
                    f"Empty optional_dependencies group name in '{source_path}'."
                )
            if not isinstance(items, list):
                raise ValidationError(
                    f"optional_dependencies['{key}'] in '{source_path}' must be a list."
                )
            result[group_name] = tuple(parse_requirement_spec(str(item))[1] for item in items)
        return result
    raise ValidationError(
        f"'optional_dependencies' in '{source_path}' must be a list or mapping of lists."
    )


def _compute_tier(
    *,
    app_id: str | None,
    version: str | None,
    healthcheck_args: tuple[str, ...],
    github_repo: str | None,
) -> int:
    if not app_id:
        return 1
    if version and healthcheck_args and github_repo:
        return 3
    return 2


def parse_pep723_full(script_path: Path) -> Pep723Metadata:
    """Parse full PEP 723 inline script metadata including [tool.labenv] fields."""
    text = script_path.read_text(encoding="utf-8", errors="replace")
    matches = [m for m in PEP723_REGEX.finditer(text) if m.group("type") == "script"]
    if not matches:
        return Pep723Metadata()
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

    try:
        data = tomllib.loads("".join(lines))
    except tomllib.TOMLDecodeError as exc:
        raise ValidationError(
            f"Invalid TOML inside PEP 723 block in '{script_path}': {exc}"
        ) from exc

    requires_py = data.get("requires-python")
    raw_deps = data.get("dependencies", [])
    if not isinstance(raw_deps, list):
        raise ValidationError(f"PEP 723 dependencies in '{script_path}' must be a list.")
    deps = tuple(parse_requirement_spec(str(item))[1] for item in raw_deps)

    tool_cfg = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    raw_labenv = tool_cfg.get("labenv")
    has_tool_labenv = isinstance(raw_labenv, dict)
    labenv_cfg = raw_labenv if isinstance(raw_labenv, dict) else {}

    schema_ver_raw = labenv_cfg.get("schema_version")
    schema_version: int | None = None
    if schema_ver_raw is not None:
        if schema_ver_raw != 1:
            raise ValidationError(
                f"Unsupported [tool.labenv].schema_version '{schema_ver_raw}' in '{script_path}'."
            )
        schema_version = int(schema_ver_raw)

    raw_app_id = labenv_cfg.get("app_id")
    app_id = (
        validate_kebab_id(str(raw_app_id), field_name="app_id")
        if raw_app_id is not None and str(raw_app_id).strip()
        else None
    )
    raw_display_name = labenv_cfg.get("display_name")
    display_name = (
        str(raw_display_name).strip()
        if raw_display_name is not None and str(raw_display_name).strip()
        else None
    )
    raw_version = labenv_cfg.get("version")
    version = (
        validate_semver(str(raw_version))
        if raw_version is not None and str(raw_version).strip()
        else None
    )
    raw_cwd = labenv_cfg.get("cwd_policy")
    cwd_policy: CwdPolicy | None = None
    if raw_cwd is not None and str(raw_cwd).strip():
        cwd_val = str(raw_cwd).strip()
        if cwd_val not in ("caller", "app_root"):
            raise ValidationError(
                f"Invalid [tool.labenv].cwd_policy '{cwd_val}' in '{script_path}'."
            )
        cwd_policy = cwd_val  # type: ignore[assignment]

    github_repo = validate_github_repo(labenv_cfg.get("github_repo"))

    raw_hc = labenv_cfg.get("healthcheck_args")
    hc_args: tuple[str, ...] = ()
    if raw_hc is not None:
        if not isinstance(raw_hc, list):
            raise ValidationError(
                f"[tool.labenv].healthcheck_args in '{script_path}' must be a list."
            )
        hc_args = tuple(str(a) for a in raw_hc)

    raw_preserve = labenv_cfg.get("preserve_paths", [])
    if not isinstance(raw_preserve, list):
        raise ValidationError(
            f"[tool.labenv].preserve_paths in '{script_path}' must be a list."
        )
    preserve_paths = tuple(str(p) for p in raw_preserve)

    raw_ext_api = labenv_cfg.get("extension_api_version")
    extension_api_version = (
        str(raw_ext_api).strip()
        if raw_ext_api is not None and str(raw_ext_api).strip()
        else None
    )

    opt_deps = _parse_optional_dependencies(
        labenv_cfg.get("optional_dependencies"), script_path
    )
    env_group, env_group_key = _validate_optional_group(
        labenv_cfg.get("env_group"), labenv_cfg.get("env_group_key")
    )

    return Pep723Metadata(
        requires_python=str(requires_py) if requires_py else None,
        dependencies=deps,
        optional_dependencies=opt_deps,
        schema_version=schema_version,
        app_id=app_id,
        display_name=display_name,
        version=version,
        cwd_policy=cwd_policy,
        github_repo=github_repo,
        preserve_paths=preserve_paths,
        healthcheck_args=hc_args,
        extension_api_version=extension_api_version,
        env_group=env_group,
        env_group_key=env_group_key,
        has_tool_labenv=has_tool_labenv,
        has_pep723_block=True,
    )


def parse_pep723_metadata(
    script_path: Path,
) -> tuple[str | None, list[str], str | None, str | None]:
    """Extract (requires_python, dependencies, env_group, env_group_key) from PEP 723 metadata."""
    meta = parse_pep723_full(script_path)
    return meta.requires_python, list(meta.dependencies), meta.env_group, meta.env_group_key


def parse_pep723_script(script_path: Path) -> tuple[str | None, list[str]]:
    """Extract (requires_python, dependencies) from PEP 723 inline metadata if present."""
    meta = parse_pep723_full(script_path)
    return meta.requires_python, list(meta.dependencies)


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
    opt_deps = _parse_optional_dependencies(raw.get("optional_dependencies"), manifest_path)

    preserve = tuple(str(p) for p in raw.get("preserve_paths", []))

    hc_args: tuple[str, ...] = ()
    hc_block = raw.get("healthcheck")
    if isinstance(hc_block, dict) and hc_block.get("args"):
        hc_args = tuple(str(a) for a in hc_block["args"])

    env_group, env_group_key = _validate_optional_group(
        raw.get("env_group"), raw.get("env_group_key")
    )

    # Tier 3 (Optimal) requires explicit healthcheck contract in addition to Tier 2.
    tier = _compute_tier(
        app_id=app_id,
        version=version,
        healthcheck_args=hc_args,
        github_repo=github_repo,
    )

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
        optional_dependencies=opt_deps,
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
    proj_opt_deps = _parse_optional_dependencies(
        project.get("optional-dependencies"), pyproject_path
    )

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
        labenv_opt_raw = labenv_cfg.get("optional_dependencies")
        opt_deps = (
            _parse_optional_dependencies(labenv_opt_raw, pyproject_path)
            if labenv_opt_raw is not None
            else proj_opt_deps
        )
        tier = _compute_tier(
            app_id=app_id,
            version=version,
            healthcheck_args=hc_args,
            github_repo=github_repo,
        )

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
            optional_dependencies=opt_deps,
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
        optional_dependencies=proj_opt_deps,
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
       - Parse PEP 723 inline metadata (including optional [tool.labenv]).
       - Plain script / deps-only PEP 723 -> Tier 1 (zero-modification).
       - [tool.labenv] with app_id -> Tier 2.
       - [tool.labenv] with app_id + version + healthcheck_args + github_repo -> Tier 3.
    2. If target is a directory:
       - labenv.manifest.json (Tier 2/3)
       - pyproject.toml [tool.labenv] (Tier 2/3)
       - pyproject.toml [project] (Tier 1)
       - Fallback directory with requirements.txt or entry PEP 723 + inferred entrypoint
    """
    canonical = canonicalize_path(target_path)
    if not canonical.exists():
        raise ValidationError(f"Target path '{canonical}' does not exist.")

    if canonical.is_file():
        if canonical.suffix.lower() != ".py":
            raise ValidationError(
                f"Single-file target '{canonical}' must be a Python (.py) script."
            )
        meta = parse_pep723_full(canonical)
        source: ClaimSource = "pep723" if meta.dependencies else "manual"
        tier = _compute_tier(
            app_id=meta.app_id,
            version=meta.version,
            healthcheck_args=meta.healthcheck_args,
            github_repo=meta.github_repo,
        )
        return DiscoveredManifest(
            install_root=canonical.parent,
            is_single_file=True,
            entry_type="script",
            entry_target=canonical.name,
            integration_tier=tier,
            app_id=meta.app_id,
            display_name=meta.display_name or meta.app_id or canonical.stem,
            version=meta.version,
            requires_python=meta.requires_python,
            cwd_policy=meta.cwd_policy or "caller",
            dependencies=meta.dependencies,
            dependency_source=source,
            github_repo=meta.github_repo,
            preserve_paths=meta.preserve_paths,
            healthcheck_args=meta.healthcheck_args,
            extension_api_version=meta.extension_api_version,
            env_group=meta.env_group,
            env_group_key=meta.env_group_key,
            optional_dependencies=meta.optional_dependencies,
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
    meta = Pep723Metadata()
    if req_file.is_file():
        deps = tuple(parse_requirements_txt(req_file))
        dep_source = "requirements_txt" if deps else "manual"
    else:
        entry_file = canonical / entry_target
        if entry_file.is_file():
            meta = parse_pep723_full(entry_file)
            if meta.dependencies:
                deps = meta.dependencies
                dep_source = "pep723"

    tier = _compute_tier(
        app_id=meta.app_id,
        version=meta.version,
        healthcheck_args=meta.healthcheck_args,
        github_repo=meta.github_repo,
    )
    return DiscoveredManifest(
        install_root=canonical,
        is_single_file=False,
        entry_type=entry_type,
        entry_target=entry_target,
        integration_tier=tier,
        app_id=meta.app_id,
        display_name=meta.display_name or meta.app_id or canonical.name,
        version=meta.version,
        requires_python=meta.requires_python,
        cwd_policy=meta.cwd_policy or "caller",
        dependencies=deps,
        dependency_source=dep_source,
        github_repo=meta.github_repo,
        preserve_paths=meta.preserve_paths,
        healthcheck_args=meta.healthcheck_args,
        extension_api_version=meta.extension_api_version,
        env_group=meta.env_group,
        env_group_key=meta.env_group_key,
        optional_dependencies=meta.optional_dependencies,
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
