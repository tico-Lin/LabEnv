"""GitHub 3-tier controlled update engine (Manager / Extensions / Micro-Apps).

Architectural invariants enforced:
1. Pure-pointer A/B slot switching via SQLite Registry (or atomic JSON pointer for Manager):
   zero OS symlinks and zero NTFS junctions (unprivileged Windows & cloud-sync safe).
2. ActiveProcessTracker guards every overwrite and old-slot cleanup; slots with active
   processes are safely deferred with structured warnings rather than throwing WinError 32.
3. GitHub API ETag (304 Not Modified) caching, configurable cooldown, LABENV_GITHUB_TOKEN
   private-repo & rate-limit auth, cross-host redirect Authorization stripping, graceful
   offline/403/429 degradation, and strict zero-leak secret redaction.
4. Mandatory verify-before-swap supply-chain security: GNU sha256sum `checksums.txt`
   verification + Zip-Slip/Tar-Slip/symlink escape defense.
5. Mandatory linkage to Stage 3.1 PackageResolver: staged releases undergo dry-run
   dependency diff & conflict inspection exposed in StagedUpdateProposal before consent.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from packaging.version import InvalidVersion, Version

from labenv import __version__
from labenv.core.config import Settings, atomic_write_text
from labenv.core.errors import (
    ChecksumMissingError,
    ChecksumVerificationError,
    DependencyConflictError,
    LabEnvError,
    ProcessCancelledError,
    ResourceBusyError,
    UnsafeArchiveError,
    UpdateConsentRequiredError,
    UpdateError,
    UpdateHealthcheckError,
    ValidationError,
    VersionDriftConfirmationRequired,
)
from labenv.core.locks import ActiveProcessTracker, ResourceLockManager
from labenv.core.manifest import discover_extension, discover_target
from labenv.core.self_update import spawn_self_update_helper
from labenv.core.models import (
    AppRecord,
    ClaimSource,
    DependencyPlan,
    DiscoveredExtension,
    DiscoveredManifest,
    ExtensionRecord,
    ReleaseAssetInfo,
    StagedUpdateProposal,
    TransactionType,
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateConsent,
    UpdateTargetType,
)
from labenv.core.paths import (
    DataPaths,
    canonicalize_path,
    is_windows_platform,
    venv_python_path,
)
from labenv.core.process_runner import (
    CancellationToken,
    OutputCallback,
    build_isolated_env,
    run_streaming_process,
)
from labenv.core.registry import Registry
from labenv.core.resolver import PackageResolver

GITHUB_TOKEN_ENV_VAR = "LABENV_GITHUB_TOKEN"
GITHUB_API_BASE = "https://api.github.com"

_TOKEN_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{10,}"),
    re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|token)\s+)[^\s'\",;]+"),
    re.compile(r"(?i)((?:bearer|token)\s+)(?:gh[pousr]_|github_pat_)[^\s'\",;]+"),
)
_SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

ProgressCallback = Callable[[int, int | None], None]


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub GitHub tokens and authorization credentials from logs and error strings."""
    cleaned = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _TOKEN_PATTERNS[0].sub("[REDACTED]", cleaned)
    cleaned = _TOKEN_PATTERNS[1].sub("[REDACTED]", cleaned)
    cleaned = _TOKEN_PATTERNS[2].sub(r"\1[REDACTED]", cleaned)
    cleaned = _TOKEN_PATTERNS[3].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def parse_checksums_txt(content: str) -> dict[str, str]:
    """Parse standard GNU sha256sum formatted checksums.txt into {filename: sha256_lower}."""
    checksums: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _SHA256_LINE_RE.match(line)
        if not match:
            continue
        digest = match.group(1).lower()
        filename = match.group(2).strip().replace("\\", "/")
        if filename.startswith("./"):
            filename = filename[2:]
        checksums[filename] = digest
        basename = filename.rsplit("/", 1)[-1]
        checksums.setdefault(basename, digest)
    return checksums


def compute_file_sha256(path: Path, *, chunk_size: int = 65536) -> str:
    """Compute lowercase SHA-256 hex digest of a file via streaming chunks."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def rmtree_windows_safe(path: Path) -> None:
    """Remove a directory tree, clearing Windows read-only bits before unlink."""
    if not path.exists():
        return

    def _onexc(func, target_path, exc) -> None:
        if isinstance(exc, PermissionError):
            try:
                os.chmod(target_path, stat.S_IWRITE | stat.S_IREAD)
                func(target_path)
                return
            except OSError:
                pass
        raise exc

    shutil.rmtree(path, onexc=_onexc)


def _validate_archive_member_path(member_name: str, dest_root: Path) -> Path:
    """Reject Zip-Slip, Tar-Slip, absolute paths, and Windows drive prefixes."""
    normalized = member_name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or _WINDOWS_DRIVE_RE.match(normalized):
        raise UnsafeArchiveError(f"Unsafe absolute or drive-qualified archive path: '{member_name}'")

    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(part == ".." for part in parts):
        raise UnsafeArchiveError(f"Path traversal ('..') detected in archive entry: '{member_name}'")

    resolved_root = dest_root.resolve()
    target = (resolved_root / Path(*parts)).resolve() if parts else resolved_root
    if target != resolved_root and resolved_root not in target.parents:
        raise UnsafeArchiveError(f"Archive entry escapes extraction root: '{member_name}'")
    return target


def safe_extract_archive(archive_path: Path, dest_dir: Path) -> Path:
    """Safely extract .zip or .tar.gz/.tgz archive with full traversal & symlink defense.

    Returns the effective content root (automatically unwrapping a single top-level
    wrapper folder when present).
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    name_lower = archive_path.name.lower()

    if name_lower.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            # First pass: validate EVERY entry before writing a single byte.
            for info in zf.infolist():
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == stat.S_IFLNK:
                    raise UnsafeArchiveError(
                        f"Refusing to extract symlink entry from zip archive: '{info.filename}'"
                    )
                _validate_archive_member_path(info.filename, dest_dir)

            # Second pass: extract safely.
            for info in zf.infolist():
                target = _validate_archive_member_path(info.filename, dest_dir)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

    elif name_lower.endswith((".tar.gz", ".tgz", ".tar")):
        mode = "r:gz" if name_lower.endswith((".tar.gz", ".tgz")) else "r:"
        with tarfile.open(archive_path, mode) as tf:
            members = tf.getmembers()
            for member in members:
                if member.issym() or member.islnk():
                    raise UnsafeArchiveError(
                        f"Refusing to extract link entry from tar archive: '{member.name}'"
                    )
                if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                    raise UnsafeArchiveError(
                        f"Refusing to extract special device entry from tar archive: '{member.name}'"
                    )
                _validate_archive_member_path(member.name, dest_dir)

            for member in members:
                target = _validate_archive_member_path(member.name, dest_dir)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, target.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
    else:
        raise UnsafeArchiveError(
            f"Unsupported release archive format: '{archive_path.name}'. Expected .zip or .tar.gz."
        )

    # Unwrap single top-level wrapper folder (e.g. GitHub's repo-v1.2.0/).
    entries = [p for p in dest_dir.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest_dir


# ----------------------------------------------------------------------
# Pluggable HTTP Transport (Zero Heavy Dependencies + Mockable for Tests)
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    headers: Mapping[str, str]
    body: bytes = b""

    def header(self, name: str) -> str | None:
        lower = name.lower()
        for k, v in self.headers.items():
            if k.lower() == lower:
                return v
        return None


class HttpTransport(Protocol):
    def get(self, url: str, headers: Mapping[str, str], *, timeout: float = 15.0) -> HttpResponse:
        ...

    def download(
        self,
        url: str,
        dest: Path,
        headers: Mapping[str, str],
        *,
        timeout: float = 60.0,
        cancel_token: CancellationToken | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> int:
        ...


class _CrossHostAuthStrippingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strips Authorization header whenever a redirect crosses hosts (e.g. GitHub -> S3)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_host = urllib.parse.urlparse(req.full_url).netloc.lower()
        new_host = urllib.parse.urlparse(newurl).netloc.lower()
        if old_host != new_host:
            for key in list(new_req.headers.keys()):
                if key.lower() == "authorization":
                    del new_req.headers[key]
            for key in list(new_req.unredirected_hdrs.keys()):
                if key.lower() == "authorization":
                    del new_req.unredirected_hdrs[key]
        return new_req


class UrllibHttpTransport:
    """Stdlib HTTPS transport with cross-host auth stripping and streaming cancellation."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_CrossHostAuthStrippingRedirectHandler())

    def get(self, url: str, headers: Mapping[str, str], *, timeout: float = 15.0) -> HttpResponse:
        req = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return HttpResponse(
                    status_code=int(resp.status),
                    headers=dict(resp.headers.items()),
                    body=resp.read(),
                )
        except urllib.error.HTTPError as err:
            body = b""
            try:
                body = err.read()
            except Exception:
                pass
            return HttpResponse(
                status_code=int(err.code),
                headers=dict(err.headers.items()) if err.headers else {},
                body=body,
            )

    def download(
        self,
        url: str,
        dest: Path,
        headers: Mapping[str, str],
        *,
        timeout: float = 60.0,
        cancel_token: CancellationToken | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> int:
        req = urllib.request.Request(url, headers=dict(headers), method="GET")
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with self._opener.open(req, timeout=timeout) as resp:
            raw_len = resp.headers.get("Content-Length")
            total = int(raw_len) if raw_len and raw_len.isdigit() else None
            with dest.open("wb") as handle:
                while True:
                    if cancel_token is not None and cancel_token.is_cancelled:
                        raise ProcessCancelledError("Download cancelled by user.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    handle.write(chunk)
                    written += len(chunk)
                    if on_progress is not None:
                        on_progress(written, total)
        return written


# ----------------------------------------------------------------------
# GitHub Release Metadata Client (ETag, Private Repo PAT, Rate-Limit Guard)
# ----------------------------------------------------------------------

def _current_platform_tags() -> tuple[str, ...]:
    machine = platform.machine().lower()
    if is_windows_platform():
        arch = "arm64" if "arm" in machine else "amd64"
        return (f"win-{arch}", f"windows-{arch}", "win64", "win")
    if sys.platform == "darwin":
        arch = "arm64" if "arm" in machine else "x86_64"
        return (f"macos-{arch}", f"darwin-{arch}", "macos")
    arch = "arm64" if ("aarch64" in machine or "arm" in machine) else "x86_64"
    return (f"linux-{arch}", "linux-amd64" if arch == "x86_64" else f"linux-{arch}", "linux")


def select_release_assets(
    assets_raw: Sequence[Mapping[str, Any]],
    *,
    target_id: str,
    platform_tags: Sequence[str] | None = None,
) -> tuple[ReleaseAssetInfo | None, ReleaseAssetInfo | None]:
    """Select the best matching release archive and optional checksums.txt asset."""
    tags = tuple(t.lower() for t in (platform_tags or _current_platform_tags()))
    checksums_asset: ReleaseAssetInfo | None = None
    archives: list[ReleaseAssetInfo] = []

    for item in assets_raw:
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        download_url = str(item.get("browser_download_url") or item.get("url") or "").strip()
        api_url = str(item.get("url") or "").strip() or None
        size = int(item.get("size") or 0)
        digest_raw = str(item.get("digest") or "").strip()
        digest_sha256: str | None = None
        if digest_raw.lower().startswith("sha256:"):
            candidate = digest_raw.split(":", 1)[1].strip().lower()
            if len(candidate) == 64:
                digest_sha256 = candidate

        info = ReleaseAssetInfo(
            name=name,
            download_url=download_url,
            api_url=api_url,
            size_bytes=size,
            digest_sha256=digest_sha256,
        )
        if name.lower() == "checksums.txt":
            checksums_asset = info
        elif name.lower().endswith((".zip", ".tar.gz", ".tgz")):
            archives.append(info)

    if not archives:
        return None, checksums_asset

    target_lower = target_id.lower()

    def _score(asset: ReleaseAssetInfo) -> tuple[int, int]:
        n = asset.name.lower()
        has_id = 1 if target_lower in n else 0
        if any(f"-{tag}." in n or f"_{tag}." in n for tag in tags):
            return (4 + has_id, 1 if n.endswith(".zip") else 0)
        if "-any." in n or "_any." in n:
            return (2 + has_id, 1 if n.endswith(".zip") else 0)
        return (has_id, 1 if n.endswith(".zip") else 0)

    best = max(archives, key=_score)
    return best, checksums_asset


def _normalize_tag_version(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith(("v", "V")) and len(cleaned) > 1 and cleaned[1].isdigit():
        return cleaned[1:]
    return cleaned


def _is_newer_version(current: str | None, latest: str | None) -> bool:
    if not latest:
        return False
    if not current:
        return True
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return latest != current


class GitHubReleaseClient:
    """Rate-limit-aware GitHub Releases client with ETag and LABENV_GITHUB_TOKEN auth."""

    def __init__(
        self,
        *,
        transport: HttpTransport | None = None,
        token_provider: Callable[[], str | None] | None = None,
        api_base: str = GITHUB_API_BASE,
    ) -> None:
        self.transport: HttpTransport = transport or UrllibHttpTransport()
        self._token_provider = token_provider or (lambda: os.environ.get(GITHUB_TOKEN_ENV_VAR))
        self.api_base = api_base.rstrip("/")

    def _active_token(self) -> str | None:
        raw = self._token_provider()
        if raw and raw.strip():
            return raw.strip()
        return None

    def _api_headers(
        self, *, etag: str | None = None, accept: str = "application/vnd.github+json"
    ) -> dict[str, str]:
        headers = {
            "Accept": accept,
            "User-Agent": f"LabEnv/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if etag:
            headers["If-None-Match"] = etag
        token = self._active_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def fetch_latest_release(
        self,
        github_repo: str,
        *,
        etag: str | None = None,
        timeout: float = 15.0,
    ) -> tuple[str, dict[str, Any] | None, str | None, str | None, str]:
        """Query GitHub latest release API.

        Returns (outcome, payload_dict, new_etag, retry_after_utc, message):
        outcome in {"ok", "not_modified", "rate_limited", "offline"}.
        """
        url = f"{self.api_base}/repos/{github_repo}/releases/latest"
        token = self._active_token()
        secrets = (token,) if token else ()

        try:
            resp = self.transport.get(url, self._api_headers(etag=etag), timeout=timeout)
        except Exception as exc:
            safe_err = redact_secrets(str(exc), secrets)
            return "offline", None, etag, None, f"Network unavailable: {safe_err}"

        if resp.status_code == 304:
            return "not_modified", None, resp.header("ETag") or etag, None, "Not modified (304)."

        if resp.status_code in (403, 429):
            remaining = resp.header("X-RateLimit-Remaining")
            reset_raw = resp.header("X-RateLimit-Reset")
            retry_utc: str | None = None
            if reset_raw and reset_raw.isdigit():
                retry_utc = datetime.fromtimestamp(int(reset_raw), tz=timezone.utc).isoformat(
                    timespec="seconds"
                )
            if resp.status_code == 429 or remaining == "0" or retry_utc is not None:
                hint = (
                    f"GitHub API rate limit reached (retry after {retry_utc}). "
                    f"Set {GITHUB_TOKEN_ENV_VAR} to raise quota to 5,000 req/hr."
                    if retry_utc
                    else f"GitHub API rate limit reached. Set {GITHUB_TOKEN_ENV_VAR}."
                )
                return "rate_limited", None, etag, retry_utc, hint
            safe_body = redact_secrets(resp.body.decode("utf-8", errors="replace"), secrets)
            return "offline", None, etag, None, f"GitHub HTTP {resp.status_code}: {safe_body[:200]}"

        if resp.status_code != 200:
            safe_body = redact_secrets(resp.body.decode("utf-8", errors="replace"), secrets)
            return "offline", None, etag, None, f"GitHub HTTP {resp.status_code}: {safe_body[:200]}"

        try:
            payload = json.loads(resp.body.decode("utf-8"))
        except Exception as exc:
            return "offline", None, etag, None, f"Malformed GitHub JSON response: {exc}"

        return "ok", payload, resp.header("ETag"), None, "Fetched latest release."

    def download_asset(
        self,
        asset: ReleaseAssetInfo,
        dest: Path,
        *,
        cancel_token: CancellationToken | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> Path:
        """Download a release asset using API URL + Bearer auth for private repos when token set."""
        token = self._active_token()
        secrets = (token,) if token else ()

        if token and asset.api_url:
            url = asset.api_url
            headers = self._api_headers(accept="application/octet-stream")
        else:
            url = asset.download_url or asset.api_url or ""
            headers = {"User-Agent": f"LabEnv/{__version__}"}
            if token and url.startswith(self.api_base):
                headers["Authorization"] = f"Bearer {token}"
                headers["Accept"] = "application/octet-stream"

        if not url:
            raise UpdateError(f"Release asset '{asset.name}' has no valid download URL.")

        try:
            self.transport.download(
                url,
                dest,
                headers,
                cancel_token=cancel_token,
                on_progress=on_progress,
            )
            return dest
        except ProcessCancelledError:
            raise
        except Exception as exc:
            safe_msg = redact_secrets(str(exc), secrets)
            raise UpdateError(f"Failed to download '{asset.name}': {safe_msg}") from exc

    def fetch_text_asset(self, asset: ReleaseAssetInfo) -> str:
        """Download a small text asset such as checksums.txt safely in memory."""
        token = self._active_token()
        secrets = (token,) if token else ()
        if token and asset.api_url:
            url = asset.api_url
            headers = self._api_headers(accept="application/octet-stream")
        else:
            url = asset.download_url or asset.api_url or ""
            headers = {"User-Agent": f"LabEnv/{__version__}"}
            if token and url.startswith(self.api_base):
                headers["Authorization"] = f"Bearer {token}"
                headers["Accept"] = "application/octet-stream"

        try:
            resp = self.transport.get(url, headers, timeout=20.0)
        except Exception as exc:
            raise UpdateError(
                f"Failed to fetch '{asset.name}': {redact_secrets(str(exc), secrets)}"
            ) from exc
        if resp.status_code != 200:
            raise UpdateError(
                f"Failed to fetch '{asset.name}' (HTTP {resp.status_code})."
            )
        return resp.body.decode("utf-8", errors="replace")


# ----------------------------------------------------------------------
# Controlled 3-Tier Updater (Check -> Consent -> Stage+Verify+DepPlan -> Apply/Rollback)
# ----------------------------------------------------------------------

def _copy_preserve_paths(old_root: Path, new_root: Path, preserve_paths: Sequence[str]) -> list[str]:
    """Copy legacy preserve_paths safely from old_root into new_root without path traversal."""
    warnings: list[str] = []
    if not preserve_paths or not old_root.is_dir():
        return warnings

    old_resolved = old_root.resolve()
    new_resolved = new_root.resolve()
    for rel in preserve_paths:
        cleaned = rel.strip().replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or _WINDOWS_DRIVE_RE.match(cleaned) or ".." in cleaned.split("/"):
            warnings.append(f"Skipped unsafe preserve_path entry: '{rel}'.")
            continue
        src = (old_resolved / cleaned).resolve()
        dst = (new_resolved / cleaned).resolve()
        if old_resolved not in src.parents and src != old_resolved:
            warnings.append(f"Skipped out-of-bounds preserve_path: '{rel}'.")
            continue
        if new_resolved not in dst.parents:
            warnings.append(f"Skipped out-of-bounds preserve target: '{rel}'.")
            continue
        if not src.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    return warnings


class ControlledUpdater:
    """Enforces 3-tier controlled GitHub updates with pure-pointer A/B slots and dep governance."""

    def __init__(
        self,
        *,
        paths: DataPaths,
        settings: Settings,
        registry: Registry,
        locks: ResourceLockManager,
        active_processes: ActiveProcessTracker,
        resolver: PackageResolver,
        github: GitHubReleaseClient | None = None,
        self_update_spawner: Callable[..., Any] | None = None,
    ) -> None:
        self.paths = paths
        self.settings = settings
        self.registry = registry
        self.locks = locks
        self.active_processes = active_processes
        self.resolver = resolver
        self.github = github or GitHubReleaseClient()
        self._self_update_spawner = self_update_spawner or spawn_self_update_helper

    def _resolve_target_meta(
        self,
        target_type: UpdateTargetType,
        target_id: str,
        *,
        github_repo_override: str | None = None,
    ) -> tuple[str | None, str | None, str | None]:
        """Return (current_version, github_repo, env_id) for any of the 3 tiers."""
        if target_type == "manager":
            return __version__, github_repo_override or self.settings.manager_github_repo, None
        if target_type == "app":
            app = self.registry.get_app(target_id)
            return app.installed_version, github_repo_override or app.github_repo, app.env_id
        if target_type == "extension":
            ext = self.registry.get_extension(target_id)
            return ext.installed_version, github_repo_override or ext.github_repo, ext.env_id
        raise ValidationError(f"Unsupported update target_type: {target_type}")

    @staticmethod
    def _tx_type_for(target_type: UpdateTargetType) -> TransactionType:
        if target_type == "manager":
            return "update_manager"
        if target_type == "extension":
            return "update_ext"
        return "update_app"

    @staticmethod
    def _build_check_from_release_meta(
        *,
        target_type: UpdateTargetType,
        target_id: str,
        github_repo: str,
        current_version: str | None,
        meta: Mapping[str, Any],
        from_cache: bool,
        status_override: str | None = None,
        retry_after_utc: str | None = None,
        message: str = "",
    ) -> UpdateCheckResult:
        tag = str(meta.get("tag_name") or "")
        latest = _normalize_tag_version(tag) if tag else None
        notes = str(meta.get("body") or "")
        asset, checksums_asset = select_release_assets(
            meta.get("assets", []), target_id=target_id
        )
        has_checksum = bool(checksums_asset is not None or (asset and asset.digest_sha256))
        if status_override in ("offline", "rate_limited"):
            status = status_override
        else:
            status = "update_available" if _is_newer_version(current_version, latest) else "up_to_date"

        return UpdateCheckResult(
            target_type=target_type,
            target_id=target_id,
            github_repo=github_repo,
            status=status,  # type: ignore[arg-type]
            current_version=current_version,
            latest_version=latest,
            release_tag=tag or None,
            release_notes=notes,
            asset=asset,
            checksums_asset=checksums_asset,
            has_checksum_source=has_checksum,
            from_cache=from_cache,
            retry_after_utc=retry_after_utc,
            message=message,
        )

    # ------------------------------------------------------------------
    # Step 1: Check Version (Read-Only, ETag + Cooldown + Offline Degradation)
    # ------------------------------------------------------------------

    def check_update(
        self,
        target_type: UpdateTargetType,
        target_id: str,
        *,
        github_repo: str | None = None,
        force: bool = False,
    ) -> UpdateCheckResult:
        """Check GitHub Releases for updates without downloading or modifying any local files."""
        current_version, repo, _ = self._resolve_target_meta(
            target_type, target_id, github_repo_override=github_repo
        )
        if not repo:
            return UpdateCheckResult(
                target_type=target_type,
                target_id=target_id,
                github_repo=None,
                status="no_repo",
                current_version=current_version,
                latest_version=None,
                message=f"Target '{target_id}' has no configured github_repo.",
            )

        cached = self.registry.get_update_cache(target_type, target_id)
        cached_rec = cached[0] if cached else None
        cached_meta = cached[1] if cached else None
        now_dt = datetime.now(timezone.utc)

        # Cooldown cache hit -> 0 HTTP requests.
        if (
            not force
            and cached_rec is not None
            and cached_meta is not None
            and cached_rec.github_repo == repo
        ):
            try:
                checked_dt = datetime.fromisoformat(cached_rec.checked_at)
                cooldown = timedelta(minutes=self.settings.update_check_cooldown_minutes)
                if now_dt - checked_dt < cooldown:
                    return self._build_check_from_release_meta(
                        target_type=target_type,
                        target_id=target_id,
                        github_repo=repo,
                        current_version=current_version,
                        meta=cached_meta,
                        from_cache=True,
                        message="Served from local metadata cache (within cooldown).",
                    )
            except ValueError:
                pass

        etag = cached_rec.etag if (cached_rec and cached_rec.github_repo == repo) else None
        if self.settings.offline_mode:
            outcome, payload, new_etag, retry_utc, msg = (
                "offline", None, etag, None, "Offline mode enabled; GitHub request skipped.",
            )
        else:
            outcome, payload, new_etag, retry_utc, msg = self.github.fetch_latest_release(
                repo, etag=etag
            )

        if outcome == "not_modified" and cached_meta is not None:
            self.registry.upsert_update_cache(
                target_type=target_type,
                target_id=target_id,
                github_repo=repo,
                etag=new_etag,
                latest_version=cached_rec.latest_version if cached_rec else None,
                release_notes=cached_rec.release_notes if cached_rec else None,
                asset_url=cached_rec.asset_url if cached_rec else None,
                asset_sha256=cached_rec.asset_sha256 if cached_rec else None,
                release_meta=cached_meta,
            )
            return self._build_check_from_release_meta(
                target_type=target_type,
                target_id=target_id,
                github_repo=repo,
                current_version=current_version,
                meta=cached_meta,
                from_cache=True,
                message="Up to date via ETag 304 Not Modified (0 quota used).",
            )

        if outcome == "ok" and payload is not None:
            tag = str(payload.get("tag_name") or "")
            latest = _normalize_tag_version(tag) if tag else None
            asset, _ = select_release_assets(payload.get("assets", []), target_id=target_id)
            compact_meta = {
                "tag_name": tag,
                "body": str(payload.get("body") or ""),
                "assets": [
                    {
                        "name": a.get("name"),
                        "browser_download_url": a.get("browser_download_url"),
                        "url": a.get("url"),
                        "size": a.get("size"),
                        "digest": a.get("digest"),
                    }
                    for a in payload.get("assets", [])
                ],
            }
            self.registry.upsert_update_cache(
                target_type=target_type,
                target_id=target_id,
                github_repo=repo,
                etag=new_etag,
                latest_version=latest,
                release_notes=compact_meta["body"],
                asset_url=asset.download_url if asset else None,
                asset_sha256=asset.digest_sha256 if asset else None,
                release_meta=compact_meta,
            )
            return self._build_check_from_release_meta(
                target_type=target_type,
                target_id=target_id,
                github_repo=repo,
                current_version=current_version,
                meta=compact_meta,
                from_cache=False,
                message=msg,
            )

        # Graceful offline / rate-limited degradation (never disrupts local apps!).
        if cached_meta is not None:
            return self._build_check_from_release_meta(
                target_type=target_type,
                target_id=target_id,
                github_repo=repo,
                current_version=current_version,
                meta=cached_meta,
                from_cache=True,
                status_override=outcome,
                retry_after_utc=retry_utc,
                message=msg,
            )

        return UpdateCheckResult(
            target_type=target_type,
            target_id=target_id,
            github_repo=repo,
            status="rate_limited" if outcome == "rate_limited" else "offline",
            current_version=current_version,
            latest_version=cached_rec.latest_version if cached_rec else None,
            from_cache=cached_rec is not None,
            retry_after_utc=retry_utc,
            message=msg,
        )

    # ------------------------------------------------------------------
    # Step 2: Stage Download, Verify SHA-256, Safe Extract & Dry-Run Dep Pre-Check
    # ------------------------------------------------------------------

    def stage_and_inspect_update(
        self,
        check: UpdateCheckResult,
        *,
        download_consent: bool,
        allow_unverified_checksum: bool = False,
        extra_uv_args: Sequence[str] = (),
        cancel_token: CancellationToken | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> StagedUpdateProposal:
        """Download into isolated staging dir, verify SHA-256, safe extract, and dry-run deps.

        Zero live slots, registry pointers, or virtual environment packages are mutated.
        """
        if not download_consent:
            raise UpdateConsentRequiredError(
                f"Explicit user consent (download_consent=True) is required before downloading "
                f"update for '{check.target_id}'."
            )
        if check.asset is None or not check.latest_version:
            raise UpdateError(
                f"No downloadable release archive found for '{check.target_id}'."
            )

        if self.settings.offline_mode:
            raise UpdateError("Offline mode enabled; update download is disabled.")

        tx_id = uuid.uuid4().hex
        staged_root = self.paths.staging_dir / tx_id
        archive_path = staged_root / check.asset.name
        extract_base = staged_root / "extracted"
        staged_root.mkdir(parents=True, exist_ok=True)

        try:
            # 1. Download archive into sandboxed staging directory.
            self.github.download_asset(
                check.asset,
                archive_path,
                cancel_token=cancel_token,
                on_progress=on_progress,
            )

            # 2. Compute and verify SHA-256 against checksums.txt or GitHub asset digest.
            actual_sha256 = compute_file_sha256(archive_path)
            expected_sha256: str | None = None
            if check.checksums_asset is not None:
                checksums_text = self.github.fetch_text_asset(check.checksums_asset)
                checksum_map = parse_checksums_txt(checksums_text)
                expected_sha256 = checksum_map.get(check.asset.name)
            if expected_sha256 is None and check.asset.digest_sha256:
                expected_sha256 = check.asset.digest_sha256.lower()

            sha256_verified = False
            if expected_sha256 is not None:
                if actual_sha256 != expected_sha256:
                    raise ChecksumVerificationError(
                        check.asset.name, expected_sha256, actual_sha256
                    )
                sha256_verified = True
            else:
                if self.settings.require_sha256_for_updates and not allow_unverified_checksum:
                    raise ChecksumMissingError(
                        f"Release '{check.latest_version}' for '{check.target_id}' does not "
                        "provide checksums.txt or an asset SHA-256 digest. Supply "
                        "allow_unverified_checksum=True only after explicit user acknowledgement."
                    )

            # 3. Extract safely with Zip-Slip / Tar-Slip / symlink escape blocking.
            extracted_dir = safe_extract_archive(archive_path, extract_base)

            # 4. Stage 3.1 PackageResolver linkage: inspect new dependencies & conflicts BEFORE switch.
            _, _, env_id = self._resolve_target_meta(check.target_type, check.target_id)
            discovered_app: DiscoveredManifest | None = None
            discovered_ext: DiscoveredExtension | None = None
            dep_plan: DependencyPlan | None = None
            dep_conflict_report: str | None = None

            if check.target_type == "app" and env_id is not None:
                discovered_app = discover_target(extracted_dir)
                if discovered_app.app_id and discovered_app.app_id != check.target_id:
                    raise ValidationError(
                        f"Staged release declares app_id '{discovered_app.app_id}', "
                        f"which does not match target '{check.target_id}'."
                    )
                try:
                    dep_plan = self.resolver.plan_transfer(
                        env_id,
                        incoming_owner=("app", check.target_id),
                        incoming_specs=discovered_app.dependencies,
                        incoming_source=discovered_app.dependency_source,
                        extra_uv_args=extra_uv_args,
                    )
                except DependencyConflictError as conflict_err:
                    dep_conflict_report = self.resolver.format_conflict_report(conflict_err)

            elif check.target_type == "extension" and env_id is not None:
                discovered_ext = discover_extension(extracted_dir)
                if discovered_ext.ext_id != check.target_id:
                    raise ValidationError(
                        f"Staged release declares ext_id '{discovered_ext.ext_id}', "
                        f"which does not match target '{check.target_id}'."
                    )
                try:
                    dep_plan = self.resolver.plan_transfer(
                        env_id,
                        incoming_owner=("extension", check.target_id),
                        incoming_specs=discovered_ext.dependencies,
                        incoming_source="manifest",
                        extra_uv_args=extra_uv_args,
                    )
                except DependencyConflictError as conflict_err:
                    dep_conflict_report = self.resolver.format_conflict_report(conflict_err)

            return StagedUpdateProposal(
                tx_id=tx_id,
                target_type=check.target_type,
                target_id=check.target_id,
                current_version=check.current_version,
                new_version=check.latest_version,
                release_notes=check.release_notes,
                asset_name=check.asset.name,
                sha256_hex=actual_sha256,
                sha256_verified=sha256_verified,
                staged_root=staged_root,
                extracted_dir=extracted_dir,
                env_id=env_id,
                discovered_manifest=discovered_app,
                discovered_extension=discovered_ext,
                dependency_plan=dep_plan,
                dependency_conflict_report=dep_conflict_report,
            )
        except Exception:
            rmtree_windows_safe(staged_root)
            raise

    def discard_staged_update(self, proposal: StagedUpdateProposal) -> None:
        """Clean up a staged update proposal when the user declines to apply it."""
        rmtree_windows_safe(proposal.staged_root)

    # ------------------------------------------------------------------
    # Step 3: Apply Update (Pure Pointer A/B Switch, Healthcheck, Auto-Rollback, Deferred Prune)
    # ------------------------------------------------------------------

    def _allocate_release_slot(
        self, releases_dir: Path, version: str, tx_id: str, *, active_app_id: str | None = None
    ) -> Path:
        safe_ver = re.sub(r"[^A-Za-z0-9._-]+", "_", version.strip())
        candidate = releases_dir / safe_ver
        if candidate.exists():
            if active_app_id and self.active_processes.is_slot_in_use(active_app_id, candidate):
                # Never overwrite a running slot on Windows; allocate a clean sibling slot.
                candidate = releases_dir / f"{safe_ver}_{tx_id[:8]}"
            else:
                candidate = releases_dir / f"{safe_ver}_{tx_id[:8]}"
        return candidate

    def _run_tier3_healthcheck(self, app: AppRecord) -> tuple[bool, str]:
        """Run Tier 3 --labenv-healthcheck (<=3s, isolated env, strict JSON status check)."""
        env_rec = self.registry.get_environment(app.env_id)
        py_exe = venv_python_path(env_rec.venv_path)

        if app.entry_type == "script":
            cmd = [str(py_exe), str(app.install_root / app.entry_target), *app.healthcheck_args]
        elif app.entry_type == "module":
            cmd = [str(py_exe), "-m", app.entry_target, *app.healthcheck_args]
        else:
            return False, f"Unsupported entry_type for healthcheck: {app.entry_type}"

        extra_env: dict[str, str] = {}
        if app.entry_type == "module":
            sep = ";" if is_windows_platform() else ":"
            roots = [str(app.install_root / "src")] if (app.install_root / "src").is_dir() else []
            roots.append(str(app.install_root))
            extra_env["PYTHONPATH"] = sep.join(roots)

        child_env = build_isolated_env(
            env_rec.venv_path,
            app_id=app.app_id,
            env_id=env_rec.env_id,
            app_root=app.install_root,
            app_data_dir=self.paths.app_data_for(app.app_id, create=True),
            extra_env=extra_env or None,
        )
        result = run_streaming_process(
            cmd,
            cwd=app.install_root,
            env=child_env,
            app_id=app.app_id,
            env_id=env_rec.env_id,
            timeout=3.0,
        )
        if result.cancelled:
            return False, "Healthcheck timed out (>3s)."
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
            return False, detail
        try:
            payload = json.loads(result.stdout.strip())
        except Exception as exc:
            return False, f"Healthcheck emitted invalid JSON: {exc}"
        status = str(payload.get("status", "")).lower()
        if status not in ("ok", "degraded"):
            return False, f"Healthcheck reported status='{status}': {payload.get('message', '')}"
        return True, str(payload.get("message", "OK"))

    def prune_old_slots(
        self,
        target_type: UpdateTargetType,
        target_id: str,
        *,
        active_slot: Path | None = None,
        previous_slot: Path | None = None,
    ) -> tuple[tuple[Path, ...], tuple[Path, ...], tuple[str, ...]]:
        """Safely prune release slots older than retain_rollback_versions.

        Checks ActiveProcessTracker before deleting any directory; active slots are
        deferred rather than triggering Windows file-lock errors.
        """
        if target_type == "app":
            releases_dir = self.paths.app_releases_dir(target_id)
            lock_app_id: str | None = target_id
            if active_slot is None:
                active_slot = self.registry.get_app(target_id).install_root
        elif target_type == "extension":
            releases_dir = self.paths.extension_releases_dir(target_id)
            ext = self.registry.get_extension(target_id)
            lock_app_id = ext.parent_app_id
            if active_slot is None:
                active_slot = ext.install_root
        else:
            releases_dir = self.paths.manager_releases_dir
            lock_app_id = None

        active_resolved = canonicalize_path(active_slot) if active_slot is not None else None
        prev_resolved = canonicalize_path(previous_slot) if previous_slot is not None else None

        all_slots = sorted(
            [p for p in releases_dir.iterdir() if p.is_dir()],
            key=lambda p: (p.stat().st_mtime_ns, p.name),
            reverse=True,
        )

        # Previous slot inside releases_dir is always kept and counts toward retain_rollback_versions.
        prev_in_releases = any(
            canonicalize_path(p) == prev_resolved for p in all_slots
        ) if prev_resolved is not None else False
        remaining_rollback_budget = max(
            0, self.settings.retain_rollback_versions - (1 if prev_in_releases else 0)
        )

        pruned: list[Path] = []
        deferred: list[Path] = []
        warnings: list[str] = []

        for slot in all_slots:
            canonical_slot = canonicalize_path(slot)
            if canonical_slot == active_resolved or canonical_slot == prev_resolved:
                continue
            if remaining_rollback_budget > 0:
                remaining_rollback_budget -= 1
                continue

            if lock_app_id and self.active_processes.is_slot_in_use(lock_app_id, canonical_slot):
                deferred.append(canonical_slot)
                warnings.append(
                    f"Deferred cleanup of old slot '{canonical_slot}' because '{lock_app_id}' "
                    "still has an active process executing from it."
                )
                continue

            try:
                rmtree_windows_safe(canonical_slot)
                pruned.append(canonical_slot)
            except PermissionError as exc:
                deferred.append(canonical_slot)
                warnings.append(
                    f"Deferred cleanup of old slot '{canonical_slot}' due to OS file lock: {exc}"
                )

        return tuple(pruned), tuple(deferred), tuple(warnings)

    def apply_staged_update(
        self,
        proposal: StagedUpdateProposal,
        *,
        consent: UpdateConsent | None,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
        defer_manager_switch: bool | None = None,
        manager_wait_pid: int | None = None,
        manager_healthcheck_cmd: Sequence[str] | None = None,
    ) -> UpdateApplyResult:
        """Apply a verified staged update after enforcing all consent & dependency gates."""
        if consent is None or not consent.approved or consent.tx_id != proposal.tx_id:
            raise UpdateConsentRequiredError(
                f"Explicit UpdateConsent matching tx_id '{proposal.tx_id}' is required before "
                f"applying update '{proposal.new_version}' to '{proposal.target_id}'.",
                tx_id=proposal.tx_id,
            )
        if not proposal.sha256_verified and self.settings.require_sha256_for_updates:
            if not consent.allow_unverified_checksum:
                raise ChecksumMissingError(
                    f"Update '{proposal.target_id}' is missing SHA-256 verification and consent "
                    "did not explicitly set allow_unverified_checksum=True."
                )
        if proposal.has_dependency_conflict:
            raise DependencyConflictError(
                env_id=proposal.env_id or "unknown",
                message=(
                    f"Update '{proposal.target_id}' -> {proposal.new_version} is blocked due to "
                    "dependency conflicts in its bound virtual environment.\n"
                    f"{proposal.dependency_conflict_report}"
                ),
                solver_output=proposal.dependency_conflict_report or "",
            )
        if proposal.has_dependency_changes and not consent.approve_dependency_changes:
            raise UpdateConsentRequiredError(
                f"Update '{proposal.target_id}' -> {proposal.new_version} modifies virtual "
                "environment dependencies. Explicit approve_dependency_changes=True is required.",
                tx_id=proposal.tx_id,
            )
        if proposal.has_dependency_drift and not consent.approve_dependency_drift:
            assert proposal.dependency_plan is not None
            raise VersionDriftConfirmationRequired(proposal.dependency_plan)

        with self.locks.update_lock(proposal.target_type, proposal.target_id):
            if proposal.target_type == "app":
                return self._apply_app_update(
                    proposal,
                    consent=consent,
                    extra_uv_args=extra_uv_args,
                    on_output=on_output,
                    cancel_token=cancel_token,
                )
            if proposal.target_type == "extension":
                return self._apply_extension_update(
                    proposal,
                    consent=consent,
                    extra_uv_args=extra_uv_args,
                    on_output=on_output,
                    cancel_token=cancel_token,
                )
            return self._apply_manager_update(
                proposal,
                defer_switch=defer_manager_switch,
                wait_pid=manager_wait_pid,
                healthcheck_cmd=manager_healthcheck_cmd,
            )

    def _apply_app_update(
        self,
        proposal: StagedUpdateProposal,
        *,
        consent: UpdateConsent,
        extra_uv_args: Sequence[str],
        on_output: OutputCallback | None,
        cancel_token: CancellationToken | None,
    ) -> UpdateApplyResult:
        with self.locks.app_lock(proposal.target_id):
            app = self.registry.get_app(proposal.target_id)
            manifest = proposal.discovered_manifest
            if manifest is None:
                raise UpdateError("Staged app proposal is missing discovered manifest.")

            releases_dir = self.paths.app_releases_dir(app.app_id)
            new_slot = self._allocate_release_slot(
                releases_dir, proposal.new_version, proposal.tx_id, active_app_id=app.app_id
            )
            previous_slot = app.install_root
            previous_claims = self.registry.list_claims(
                env_id=app.env_id, owner_type="app", owner_id=app.app_id
            )
            before_snapshot = {
                "install_root": str(app.install_root),
                "is_single_file": app.binding_anchor_key.startswith("file:"),
                "entry_type": app.entry_type,
                "entry_target": app.entry_target,
                "cwd_policy": app.cwd_policy,
                "installed_version": app.installed_version,
                "integration_tier": app.integration_tier,
                "display_name": app.display_name,
                "github_repo": app.github_repo,
                "preserve_paths": list(app.preserve_paths),
                "healthcheck_args": list(app.healthcheck_args),
                "claims": [
                    {"specifier": c.specifier, "source": c.source} for c in previous_claims
                ],
            }

            tx_id = self.registry.begin_transaction(
                "update_app", app.app_id, before_snapshot=before_snapshot
            )
            warnings: list[str] = []

            try:
                # 1. Materialize immutable release slot (no symlinks / junctions).
                shutil.copytree(proposal.extracted_dir, new_slot)

                # 2. Preserve legacy preserve_paths (app_data/<app_id> is already untouched).
                merged_preserve = list(dict.fromkeys([*app.preserve_paths, *manifest.preserve_paths]))
                warnings.extend(_copy_preserve_paths(previous_slot, new_slot, merged_preserve))

                # 3. Transfer new dependencies via Stage 3.1 PackageResolver BEFORE switching pointer.
                dep_changes_applied = 0
                if manifest.dependencies or previous_claims:
                    applied_plan = self.resolver.apply_transfer(
                        app.env_id,
                        incoming_owner=("app", app.app_id),
                        incoming_specs=manifest.dependencies,
                        incoming_source=manifest.dependency_source,
                        allow_drift=consent.approve_dependency_drift,
                        extra_uv_args=extra_uv_args,
                        on_output=on_output,
                        cancel_token=cancel_token,
                    )
                    dep_changes_applied = len(applied_plan.changes)

                # 4. Atomic pure-pointer switch in SQLite Registry.
                switched_app = self.registry.commit_app_slot_switch(
                    app.app_id,
                    new_install_root=new_slot,
                    is_single_file=manifest.is_single_file,
                    entry_type=manifest.entry_type,
                    entry_target=manifest.entry_target,
                    cwd_policy=manifest.cwd_policy,
                    installed_version=proposal.new_version,
                    integration_tier=manifest.integration_tier,
                    display_name=manifest.display_name,
                    github_repo=manifest.github_repo or app.github_repo,
                    preserve_paths=manifest.preserve_paths,
                    healthcheck_args=manifest.healthcheck_args,
                )

                # 5. Tier 3 Optimal post-switch healthcheck with automatic rollback.
                hc_passed: bool | None = None
                if switched_app.healthcheck_args:
                    ok, hc_detail = self._run_tier3_healthcheck(switched_app)
                    if not ok:
                        self._restore_app_from_snapshot(app.app_id, app.env_id, before_snapshot)
                        self.registry.finish_transaction(
                            tx_id,
                            "rolled_back",
                            after_snapshot={"failed_slot": str(new_slot)},
                            error_message=f"Healthcheck failed: {hc_detail}",
                        )
                        raise UpdateHealthcheckError(app.app_id, hc_detail, rolled_back=True)
                    hc_passed = True

                after_snapshot = {
                    "install_root": str(new_slot),
                    "installed_version": proposal.new_version,
                    "sha256": proposal.sha256_hex,
                }
                self.registry.finish_transaction(tx_id, "committed", after_snapshot=after_snapshot)

                # 6. Safe old-slot pruning guarded by ActiveProcessTracker.
                pruned, deferred, prune_warnings = self.prune_old_slots(
                    "app",
                    app.app_id,
                    active_slot=new_slot,
                    previous_slot=previous_slot,
                )
                warnings.extend(prune_warnings)
                rmtree_windows_safe(proposal.staged_root)

                return UpdateApplyResult(
                    tx_id=tx_id,
                    target_type="app",
                    target_id=app.app_id,
                    previous_version=app.installed_version,
                    new_version=proposal.new_version,
                    previous_slot=previous_slot,
                    active_slot=new_slot,
                    healthcheck_passed=hc_passed,
                    dependency_changes_applied=dep_changes_applied,
                    pruned_slots=pruned,
                    deferred_cleanups=deferred,
                    warnings=tuple(warnings),
                )
            except UpdateHealthcheckError:
                rmtree_windows_safe(proposal.staged_root)
                raise
            except Exception as exc:
                self.registry.finish_transaction(
                    tx_id, "failed", error_message=redact_secrets(str(exc))
                )
                raise

    def _apply_extension_update(
        self,
        proposal: StagedUpdateProposal,
        *,
        consent: UpdateConsent,
        extra_uv_args: Sequence[str],
        on_output: OutputCallback | None,
        cancel_token: CancellationToken | None,
    ) -> UpdateApplyResult:
        ext = self.registry.get_extension(proposal.target_id)
        disc_ext = proposal.discovered_extension
        if disc_ext is None:
            raise UpdateError("Staged extension proposal is missing labenv.ext.json metadata.")

        releases_dir = self.paths.extension_releases_dir(ext.ext_id)
        new_slot = self._allocate_release_slot(
            releases_dir, proposal.new_version, proposal.tx_id, active_app_id=ext.parent_app_id
        )
        previous_slot = ext.install_root
        previous_claims = self.registry.list_claims(
            env_id=ext.env_id, owner_type="extension", owner_id=ext.ext_id
        )
        before_snapshot = {
            "install_root": str(ext.install_root),
            "entry_target": ext.entry_target,
            "installed_version": ext.installed_version,
            "display_name": ext.display_name,
            "github_repo": ext.github_repo,
            "claims": [{"specifier": c.specifier, "source": c.source} for c in previous_claims],
        }
        tx_id = self.registry.begin_transaction(
            "update_ext", ext.ext_id, before_snapshot=before_snapshot
        )

        try:
            shutil.copytree(proposal.extracted_dir, new_slot)

            dep_changes_applied = 0
            if disc_ext.dependencies or previous_claims:
                applied_plan = self.resolver.apply_transfer(
                    ext.env_id,
                    incoming_owner=("extension", ext.ext_id),
                    incoming_specs=disc_ext.dependencies,
                    incoming_source="manifest",
                    allow_drift=consent.approve_dependency_drift,
                    extra_uv_args=extra_uv_args,
                    on_output=on_output,
                    cancel_token=cancel_token,
                )
                dep_changes_applied = len(applied_plan.changes)

            self.registry.commit_extension_slot_switch(
                ext.ext_id,
                new_install_root=new_slot,
                entry_target=disc_ext.entry_target,
                installed_version=proposal.new_version,
                display_name=disc_ext.display_name,
                github_repo=disc_ext.github_repo or ext.github_repo,
            )

            self.registry.finish_transaction(
                tx_id,
                "committed",
                after_snapshot={
                    "install_root": str(new_slot),
                    "installed_version": proposal.new_version,
                    "sha256": proposal.sha256_hex,
                },
            )
            pruned, deferred, prune_warnings = self.prune_old_slots(
                "extension",
                ext.ext_id,
                active_slot=new_slot,
                previous_slot=previous_slot,
            )
            rmtree_windows_safe(proposal.staged_root)

            return UpdateApplyResult(
                tx_id=tx_id,
                target_type="extension",
                target_id=ext.ext_id,
                previous_version=ext.installed_version,
                new_version=proposal.new_version,
                previous_slot=previous_slot,
                active_slot=new_slot,
                healthcheck_passed=None,
                dependency_changes_applied=dep_changes_applied,
                pruned_slots=pruned,
                deferred_cleanups=deferred,
                warnings=prune_warnings,
            )
        except Exception as exc:
            self.registry.finish_transaction(
                tx_id, "failed", error_message=redact_secrets(str(exc))
            )
            raise

    def _apply_manager_update(
        self,
        proposal: StagedUpdateProposal,
        *,
        defer_switch: bool | None = None,
        wait_pid: int | None = None,
        healthcheck_cmd: Sequence[str] | None = None,
    ) -> UpdateApplyResult:
        """Materialize new immutable Manager release slot and flip pointer via self-update helper."""
        pointer_file = self.paths.manager_active_slot_json
        current_pointer: dict[str, Any] = {}
        if pointer_file.is_file():
            try:
                current_pointer = json.loads(pointer_file.read_text(encoding="utf-8"))
            except Exception:
                current_pointer = {}

        previous_slot_str = current_pointer.get("active_slot")
        previous_slot = Path(previous_slot_str) if previous_slot_str else None
        previous_version = current_pointer.get("active_version") or __version__

        if wait_pid is not None:
            effective_wait_pid = int(wait_pid)
            is_deferred = effective_wait_pid > 0
        elif defer_switch is not None:
            is_deferred = bool(defer_switch)
            effective_wait_pid = os.getpid() if is_deferred else 0
        else:
            effective_wait_pid = 0
            is_deferred = False

        new_slot = self._allocate_release_slot(
            self.paths.manager_releases_dir, proposal.new_version, proposal.tx_id
        )
        before_snapshot = {
            "active_slot": previous_slot_str,
            "active_version": previous_version,
        }
        tx_id = self.registry.begin_transaction(
            "update_manager", proposal.target_id, before_snapshot=before_snapshot
        )

        try:
            shutil.copytree(proposal.extracted_dir, new_slot)
            proc = self._self_update_spawner(
                pointer_file=pointer_file,
                new_slot=str(new_slot),
                new_version=proposal.new_version,
                wait_pid=effective_wait_pid,
                healthcheck_cmd=healthcheck_cmd,
            )
            if not is_deferred and proc is not None and hasattr(proc, "wait"):
                rc = proc.wait(timeout=30.0)
                if rc not in (0, None):
                    raise UpdateError(f"Self-update helper failed with exit code {rc}.")

            self.registry.finish_transaction(
                tx_id,
                "committed",
                after_snapshot={
                    "active_slot": str(new_slot),
                    "active_version": proposal.new_version,
                    "sha256": proposal.sha256_hex,
                    "deferred_switch": is_deferred,
                },
            )
            pruned, deferred, prune_warnings = self.prune_old_slots(
                "manager",
                proposal.target_id,
                active_slot=new_slot,
                previous_slot=previous_slot,
            )
            warnings = list(prune_warnings)
            if is_deferred:
                warnings.append(
                    f"Detached self-update helper spawned (waiting for PID {effective_wait_pid} "
                    f"to exit before switching to {proposal.new_version})."
                )
            rmtree_windows_safe(proposal.staged_root)

            return UpdateApplyResult(
                tx_id=tx_id,
                target_type="manager",
                target_id=proposal.target_id,
                previous_version=previous_version,
                new_version=proposal.new_version,
                previous_slot=previous_slot,
                active_slot=new_slot,
                healthcheck_passed=None,
                dependency_changes_applied=0,
                pruned_slots=pruned,
                deferred_cleanups=deferred,
                warnings=tuple(warnings),
            )
        except Exception as exc:
            self.registry.finish_transaction(
                tx_id, "failed", error_message=redact_secrets(str(exc))
            )
            raise

    # ------------------------------------------------------------------
    # Step 4: Instant Atomic Pure-Pointer Rollback
    # ------------------------------------------------------------------

    def _restore_app_from_snapshot(
        self, app_id: str, env_id: str, snapshot: Mapping[str, Any]
    ) -> AppRecord:
        restored = self.registry.commit_app_slot_switch(
            app_id,
            new_install_root=Path(snapshot["install_root"]),
            is_single_file=bool(snapshot.get("is_single_file", False)),
            entry_type=snapshot.get("entry_type"),
            entry_target=snapshot.get("entry_target"),
            cwd_policy=snapshot.get("cwd_policy"),
            installed_version=snapshot.get("installed_version"),
            integration_tier=snapshot.get("integration_tier"),
            display_name=snapshot.get("display_name"),
            github_repo=snapshot.get("github_repo"),
            preserve_paths=snapshot.get("preserve_paths", []),
            healthcheck_args=snapshot.get("healthcheck_args", []),
        )
        old_claims = snapshot.get("claims", [])
        specs = [c["specifier"] for c in old_claims]
        source: ClaimSource = old_claims[0]["source"] if old_claims else "manifest"
        self.registry.replace_owner_claims(
            env_id=env_id,
            owner_type="app",
            owner_id=app_id,
            specifiers=specs,
            source=source,
        )
        return restored

    def rollback_update(
        self, target_type: UpdateTargetType, target_id: str
    ) -> UpdateApplyResult:
        """Atomically revert the active slot pointer back to the previous release slot."""
        tx_type = self._tx_type_for(target_type)
        with self.locks.update_lock(target_type, target_id):
            latest_tx = self.registry.get_latest_transaction(
                tx_type, target_id, status="committed"
            )
            if latest_tx is None or not latest_tx.before_snapshot_json:
                raise UpdateError(
                    f"No committed update snapshot available to roll back for '{target_id}'."
                )

            snapshot = json.loads(latest_tx.before_snapshot_json)

            if target_type == "app":
                prev_slot = Path(snapshot["install_root"])
                if not prev_slot.exists():
                    raise UpdateError(
                        f"Previous release slot '{prev_slot}' no longer exists on disk."
                    )
                current_app = self.registry.get_app(target_id)
                restored = self._restore_app_from_snapshot(
                    target_id, current_app.env_id, snapshot
                )
                self.registry.finish_transaction(latest_tx.tx_id, "rolled_back")
                return UpdateApplyResult(
                    tx_id=latest_tx.tx_id,
                    target_type="app",
                    target_id=target_id,
                    previous_version=current_app.installed_version,
                    new_version=restored.installed_version or "unknown",
                    previous_slot=current_app.install_root,
                    active_slot=restored.install_root,
                )

            if target_type == "extension":
                prev_slot = Path(snapshot["install_root"])
                if not prev_slot.exists():
                    raise UpdateError(
                        f"Previous extension slot '{prev_slot}' no longer exists on disk."
                    )
                current_ext = self.registry.get_extension(target_id)
                restored_ext = self.registry.commit_extension_slot_switch(
                    target_id,
                    new_install_root=prev_slot,
                    entry_target=snapshot.get("entry_target"),
                    installed_version=snapshot.get("installed_version"),
                    display_name=snapshot.get("display_name"),
                    github_repo=snapshot.get("github_repo"),
                )
                old_claims = snapshot.get("claims", [])
                self.registry.replace_owner_claims(
                    env_id=current_ext.env_id,
                    owner_type="extension",
                    owner_id=target_id,
                    specifiers=[c["specifier"] for c in old_claims],
                    source=old_claims[0]["source"] if old_claims else "manifest",
                )
                self.registry.finish_transaction(latest_tx.tx_id, "rolled_back")
                return UpdateApplyResult(
                    tx_id=latest_tx.tx_id,
                    target_type="extension",
                    target_id=target_id,
                    previous_version=current_ext.installed_version,
                    new_version=restored_ext.installed_version or "unknown",
                    previous_slot=current_ext.install_root,
                    active_slot=restored_ext.install_root,
                )

            # Manager pure-JSON pointer rollback.
            prev_slot_str = snapshot.get("active_slot")
            if not prev_slot_str or not Path(prev_slot_str).exists():
                raise UpdateError(
                    f"Previous manager slot '{prev_slot_str}' is unavailable on disk."
                )
            pointer_file = self.paths.manager_active_slot_json
            current_ptr = (
                json.loads(pointer_file.read_text(encoding="utf-8"))
                if pointer_file.is_file()
                else {}
            )
            reverted_ptr = {
                "schema_version": 1,
                "active_slot": prev_slot_str,
                "active_version": snapshot.get("active_version") or __version__,
                "previous_slot": current_ptr.get("active_slot"),
                "previous_version": current_ptr.get("active_version"),
                "rolled_back_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            atomic_write_text(
                pointer_file, json.dumps(reverted_ptr, indent=2, ensure_ascii=False) + "\n"
            )
            self.registry.finish_transaction(latest_tx.tx_id, "rolled_back")
            return UpdateApplyResult(
                tx_id=latest_tx.tx_id,
                target_type="manager",
                target_id=target_id,
                previous_version=current_ptr.get("active_version"),
                new_version=str(reverted_ptr["active_version"]),
                previous_slot=Path(current_ptr["active_slot"])
                if current_ptr.get("active_slot")
                else None,
                active_slot=Path(prev_slot_str),
            )
