"""Comprehensive unit & integration tests for Stage 3.2 GitHub 3-tier controlled updates.

Uses deterministic Mock GitHub API transport + real .zip/.tar.gz release archives + real
GNU sha256sum `checksums.txt` + real `uv` offline wheelhouse (PackageResolver linkage).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sqlite3
import stat
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from labenv.core.broker import LabEnvBroker
from labenv.core.errors import (
    ChecksumMissingError,
    ChecksumVerificationError,
    DependencyConflictError,
    UnsafeArchiveError,
    UpdateConsentRequiredError,
    UpdateHealthcheckError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import UpdateConsent
from labenv.core.registry import Registry
from labenv.core.updater import (
    GITHUB_TOKEN_ENV_VAR,
    GitHubReleaseClient,
    HttpResponse,
    _CrossHostAuthStrippingRedirectHandler,
    compute_file_sha256,
    parse_checksums_txt,
    redact_secrets,
    safe_extract_archive,
)


# ----------------------------------------------------------------------
# Deterministic Mock GitHub Transport & Local Archive/Wheel Builders
# ----------------------------------------------------------------------

class MockGitHubTransport:
    """In-memory mock GitHub HTTP transport recording every request & supporting ETag/auth/errors."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.releases: dict[str, dict[str, Any]] = {}
        self.etags: dict[str, str] = {}
        self.blobs: dict[str, bytes] = {}
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.fail_with_exception: Exception | None = None
        self.override_status: dict[str, tuple[int, dict[str, str], bytes]] = {}

    def register_release(
        self,
        repo: str,
        *,
        tag: str,
        body: str,
        assets: list[tuple[str, bytes, bool]],
        etag: str = '"etag-v1"',
        include_checksums_txt: bool = True,
        corrupt_checksums_txt: bool = False,
    ) -> None:
        """Register a release with real archive bytes and optional GNU sha256sum checksums.txt.

        Each asset tuple is (filename, content_bytes, attach_api_digest).
        """
        asset_entries: list[dict[str, Any]] = []
        checksum_lines: list[str] = []
        idx = 1

        for filename, data, attach_digest in assets:
            sha = hashlib.sha256(data).hexdigest()
            dl_url = f"https://github.com/{repo}/releases/download/{tag}/{filename}"
            api_url = f"https://api.github.com/repos/{repo}/releases/assets/{idx}"
            self.blobs[dl_url] = data
            self.blobs[api_url] = data
            entry: dict[str, Any] = {
                "name": filename,
                "browser_download_url": dl_url,
                "url": api_url,
                "size": len(data),
            }
            if attach_digest:
                entry["digest"] = f"sha256:{sha}"
            asset_entries.append(entry)
            if corrupt_checksums_txt:
                checksum_lines.append(f"{'0' * 64}  {filename}")
            else:
                checksum_lines.append(f"{sha}  {filename}")
            idx += 1

        if include_checksums_txt:
            cs_bytes = ("\n".join(checksum_lines) + "\n").encode("utf-8")
            cs_dl = f"https://github.com/{repo}/releases/download/{tag}/checksums.txt"
            cs_api = f"https://api.github.com/repos/{repo}/releases/assets/999"
            self.blobs[cs_dl] = cs_bytes
            self.blobs[cs_api] = cs_bytes
            asset_entries.append(
                {
                    "name": "checksums.txt",
                    "browser_download_url": cs_dl,
                    "url": cs_api,
                    "size": len(cs_bytes),
                }
            )

        self.releases[repo] = {
            "tag_name": tag,
            "body": body,
            "assets": asset_entries,
        }
        self.etags[repo] = etag

    def get(self, url: str, headers: Mapping[str, str], *, timeout: float = 15.0) -> HttpResponse:
        self.calls.append(("GET", url, dict(headers)))
        if self.fail_with_exception is not None:
            raise self.fail_with_exception
        if url in self.override_status:
            code, hdrs, body = self.override_status[url]
            return HttpResponse(status_code=code, headers=hdrs, body=body)
        if url in self.blobs:
            return HttpResponse(status_code=200, headers={}, body=self.blobs[url])

        # Latest release endpoint.
        prefix = "https://api.github.com/repos/"
        suffix = "/releases/latest"
        if url.startswith(prefix) and url.endswith(suffix):
            repo = url[len(prefix) : -len(suffix)]
            if repo in self.releases:
                req_etag = headers.get("If-None-Match")
                cur_etag = self.etags.get(repo)
                if req_etag and cur_etag and req_etag == cur_etag:
                    return HttpResponse(status_code=304, headers={"ETag": cur_etag}, body=b"")
                payload = json.dumps(self.releases[repo]).encode("utf-8")
                return HttpResponse(
                    status_code=200,
                    headers={"ETag": cur_etag or ""},
                    body=payload,
                )
        return HttpResponse(status_code=404, headers={}, body=b'{"message": "Not Found"}')

    def download(
        self,
        url: str,
        dest: Path,
        headers: Mapping[str, str],
        *,
        timeout: float = 60.0,
        cancel_token=None,
        on_progress=None,
    ) -> int:
        self.calls.append(("DOWNLOAD", url, dict(headers)))
        if self.fail_with_exception is not None:
            raise self.fail_with_exception
        if url not in self.blobs:
            raise RuntimeError(f"Mock asset URL not found: {url}")
        data = self.blobs[url]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        if on_progress is not None:
            on_progress(len(data), len(data))
        return len(data)


def _make_zip_bytes(files: dict[str, str | bytes], *, wrap_dir: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            arcname = f"{wrap_dir}/{rel}" if wrap_dir else rel
            zf.writestr(arcname, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


def _build_local_wheel(
    wheel_dir: Path,
    dist_name: str,
    version: str,
    *,
    requires_dist: Sequence[str] = (),
) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    mod_name = dist_name.replace("-", "_")
    dist_info = f"{mod_name}-{version}.dist-info"
    whl_path = wheel_dir / f"{mod_name}-{version}-py3-none-any.whl"

    meta = ["Metadata-Version: 2.1", f"Name: {dist_name}", f"Version: {version}"]
    meta.extend(f"Requires-Dist: {r}" for r in requires_dist)
    files = {
        f"{mod_name}/__init__.py": f'__version__ = "{version}"\n'.encode("utf-8"),
        f"{dist_info}/METADATA": ("\n".join(meta) + "\n").encode("utf-8"),
        f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: labenv-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record_lines: list[str] = []
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, content in files.items():
            zf.writestr(arc, content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            record_lines.append(f"{arc},sha256={digest},{len(content)}")
        rec_name = f"{dist_info}/RECORD"
        record_lines.append(f"{rec_name},,")
        zf.writestr(rec_name, ("\n".join(record_lines) + "\n").encode("utf-8"))
    return whl_path


def _make_app_release_zip(
    *,
    app_id: str,
    version: str,
    dependencies: list[str],
    github_repo: str,
    healthcheck_ok: bool = True,
    preserve_paths: list[str] | None = None,
    wrap_dir: str | None = None,
) -> bytes:
    manifest = {
        "schema_version": 1,
        "app_id": app_id,
        "display_name": f"{app_id} {version}",
        "version": version,
        "entry": {"type": "script", "target": "main.py", "cwd_policy": "caller"},
        "dependencies": dependencies,
        "github_repo": github_repo,
        "preserve_paths": preserve_paths or [],
        "healthcheck": {"args": ["--labenv-healthcheck"], "timeout_seconds": 3},
    }
    hc_status = "ok" if healthcheck_ok else "error"
    hc_exit = 0 if healthcheck_ok else 1
    main_py = (
        "import json, os, sys\n"
        "if '--labenv-healthcheck' in sys.argv:\n"
        f"    print(json.dumps({{'status': {hc_status!r}, 'app_id': {app_id!r}, 'version': {version!r}, 'message': 'hc'}}))\n"
        f"    raise SystemExit({hc_exit})\n"
        "extras = {}\n"
        "for mod in ('demo_lib', 'ext_addon'):\n"
        "    try:\n"
        "        extras[mod] = __import__(mod).__version__\n"
        "    except ImportError:\n"
        "        extras[mod] = None\n"
        f"print(json.dumps({{'version': {version!r}, 'extras': extras, 'data_dir': os.environ.get('LABENV_APP_DATA_DIR')}}))\n"
    )
    return _make_zip_bytes(
        {
            "labenv.manifest.json": json.dumps(manifest, indent=2),
            "main.py": main_py,
        },
        wrap_dir=wrap_dir,
    )


@pytest.fixture
def offline_wheelhouse(tmp_path: Path) -> Path:
    wheels = tmp_path / "wheelhouse"
    _build_local_wheel(wheels, "demo-lib", "1.0.0")
    _build_local_wheel(wheels, "demo-lib", "1.5.0")
    _build_local_wheel(wheels, "demo-lib", "2.0.0")
    _build_local_wheel(wheels, "ext-addon", "1.0.0", requires_dist=["demo-lib>=1.0,<2.0"])
    _build_local_wheel(wheels, "ext-breaking", "1.0.0", requires_dist=["demo-lib>=2.0"])
    return wheels


# ----------------------------------------------------------------------
# 1. Security Primitives: Redaction, Checksums, Zip-Slip/Tar-Slip, Redirect Auth Strip
# ----------------------------------------------------------------------

def test_secret_redaction_and_cross_host_redirect_auth_stripping() -> None:
    secret_pat = "ghp_" + "TestDummyLabToken1234567890"
    fine_grained_pat = "github_pat_" + "TestDummyABCDEFGHIJ12345"
    leaked = f"HTTP 403 failed with Authorization: Bearer {secret_pat} and {fine_grained_pat}"
    redacted = redact_secrets(leaked, extra_secrets=[secret_pat])
    assert secret_pat not in redacted
    assert fine_grained_pat not in redacted
    assert "[REDACTED]" in redacted

    handler = _CrossHostAuthStrippingRedirectHandler()
    orig_req = urllib.request.Request(
        "https://api.github.com/repos/my-lab/private-tool/releases/assets/42",
        headers={"Authorization": f"Bearer {secret_pat}", "Accept": "application/octet-stream"},
    )
    # Cross-host redirect (GitHub API -> objects.githubusercontent.com) MUST strip Authorization.
    cross_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://objects.githubusercontent.com/signed-blob"
    )
    assert cross_req is not None
    assert all(k.lower() != "authorization" for k in cross_req.headers)
    assert all(k.lower() != "authorization" for k in cross_req.unredirected_hdrs)

    # Same-host redirect preserves Authorization.
    same_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://api.github.com/repos/my-lab/new-name/releases/assets/42"
    )
    assert same_req is not None
    assert any(k.lower() == "authorization" for k in same_req.headers)


def test_parse_gnu_sha256sum_checksums_txt() -> None:
    h1 = "a" * 64
    h2 = "B" * 64
    content = f"# Generated by GitHub Actions\n{h1}  xas-plotter-v1.1.0-any.zip\n{h2} *./dist/tool.tar.gz\n"
    parsed = parse_checksums_txt(content)
    assert parsed["xas-plotter-v1.1.0-any.zip"] == h1
    assert parsed["dist/tool.tar.gz"] == h2.lower()
    assert parsed["tool.tar.gz"] == h2.lower()


def test_safe_extract_blocks_zip_slip_tar_slip_and_symlinks(tmp_path: Path) -> None:
    # Malicious ZIP with '../' traversal.
    evil_zip = tmp_path / "evil_traversal.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside.py", "print('pwned')")
    with pytest.raises(UnsafeArchiveError, match="traversal"):
        safe_extract_archive(evil_zip, tmp_path / "extract_zip")
    assert not (tmp_path / "outside.py").exists()

    # Malicious ZIP with Windows drive path.
    win_zip = tmp_path / "evil_win.zip"
    with zipfile.ZipFile(win_zip, "w") as zf:
        zf.writestr("C:/Windows/evil.py", "print('pwned')")
    with pytest.raises(UnsafeArchiveError, match="absolute or drive-qualified"):
        safe_extract_archive(win_zip, tmp_path / "extract_win")

    # Malicious ZIP containing a Unix symlink.
    sym_zip = tmp_path / "evil_sym.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("escape_link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(UnsafeArchiveError, match="symlink"):
        safe_extract_archive(sym_zip, tmp_path / "extract_sym")

    # Malicious TAR with symlink and traversal.
    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        ti = tarfile.TarInfo("badlink")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)
    with pytest.raises(UnsafeArchiveError, match="link"):
        safe_extract_archive(evil_tar, tmp_path / "extract_tar")


# ----------------------------------------------------------------------
# 2. GitHub API: ETag 304, Cooldown, Private PAT Auth, Zero Leak, Offline/429 Degradation
# ----------------------------------------------------------------------

def test_github_etag_cooldown_private_token_and_offline_degradation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_pat = "ghp_" + "LabPrivateRepoDummy9876543210"
    monkeypatch.setenv(GITHUB_TOKEN_ENV_VAR, secret_pat)

    transport = MockGitHubTransport()
    repo = "my-lab/xas-plotter"
    archive_bytes = _make_app_release_zip(
        app_id="xas-plotter",
        version="1.2.0",
        dependencies=[],
        github_repo=repo,
    )
    transport.register_release(
        repo,
        tag="v1.2.0",
        body="## Changelog\n- Faster baseline fit",
        assets=[("xas-plotter-v1.2.0-any.zip", archive_bytes, False)],
        etag='"etag-120"',
    )

    gh = GitHubReleaseClient(transport=transport)
    broker = LabEnvBroker(data_root=tmp_path / "data", github_client=gh)
    broker.create_environment("env-a", python="3.12")

    v1_dir = tmp_path / "v1_app"
    v1_dir.mkdir()
    (v1_dir / "labenv.manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "xas-plotter",
                "display_name": "XAS Plotter",
                "version": "1.0.0",
                "entry": {"type": "script", "target": "main.py", "cwd_policy": "caller"},
                "dependencies": [],
                "github_repo": repo,
            }
        ),
        encoding="utf-8",
    )
    (v1_dir / "main.py").write_text("print('1.0.0')\n", encoding="utf-8")
    broker.bind_target(v1_dir, env_id="env-a")

    # First check hits GitHub API WITH Bearer token from LABENV_GITHUB_TOKEN.
    c1 = broker.updater.check_update("app", "xas-plotter")
    assert c1.status == "update_available"
    assert c1.latest_version == "1.2.0"
    assert c1.from_cache is False
    assert c1.has_checksum_source is True
    assert len(transport.calls) == 1
    assert transport.calls[0][2]["Authorization"] == f"Bearer {secret_pat}"

    # Second check within cooldown uses local SQLite cache -> ZERO HTTP requests!
    c2 = broker.updater.check_update("app", "xas-plotter", force=False)
    assert c2.from_cache is True
    assert c2.latest_version == "1.2.0"
    assert len(transport.calls) == 1

    # Forced check sends If-None-Match ETag -> receives 304 Not Modified (0 quota consumed).
    c3 = broker.updater.check_update("app", "xas-plotter", force=True)
    assert c3.from_cache is True
    assert c3.status == "update_available"
    assert transport.calls[1][2]["If-None-Match"] == '"etag-120"'

    # Simulate 403 rate-limit hit -> graceful degradation with retry_after_utc & cached info.
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    transport.override_status[api_url] = (
        403,
        {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000000"},
        f"API rate limit exceeded for token {secret_pat}".encode("utf-8"),
    )
    c4 = broker.updater.check_update("app", "xas-plotter", force=True)
    assert c4.status == "rate_limited"
    assert c4.retry_after_utc is not None
    assert c4.latest_version == "1.2.0"  # Graceful cached fallback!
    assert secret_pat not in c4.message

    # Simulate network failure echoing token -> token MUST be redacted from message!
    transport.override_status.clear()
    transport.fail_with_exception = ConnectionError(f"Proxy error Authorization: Bearer {secret_pat}")
    c5 = broker.updater.check_update("app", "xas-plotter", force=True)
    assert c5.status == "offline"
    assert secret_pat not in c5.message
    assert "[REDACTED]" in c5.message

    # Verify token was NEVER persisted in SQLite registry.
    raw_db_bytes = broker.paths.registry_db.read_bytes()
    assert secret_pat.encode("utf-8") not in raw_db_bytes


# ----------------------------------------------------------------------
# 3. Full End-to-End Micro-App Update: Consent, SHA-256, Dep Linkage, A/B Pointer, Healthcheck,
#    Conflict Blocking, Deferred Pruning, and Rollback
# ----------------------------------------------------------------------

def test_end_to_end_app_update_dep_linkage_conflict_healthcheck_and_deferred_pruning(
    tmp_path: Path,
    offline_wheelhouse: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(GITHUB_TOKEN_ENV_VAR, "ghp_" + "PrivateDownloadDummy12345")
    uv_offline = ["--no-index", "--find-links", str(offline_wheelhouse)]
    repo = "my-lab/xas-plotter"
    transport = MockGitHubTransport()
    gh = GitHubReleaseClient(transport=transport)

    broker = LabEnvBroker(data_root=tmp_path / "data", github_client=gh)
    broker.settings.retain_rollback_versions = 1
    broker.create_environment("science-py312", python="3.12")

    # Install initial v1.0.0 inside managed releases dir + user data + legacy preserve_paths file.
    slot_v1 = broker.paths.app_releases_dir("xas-plotter") / "1.0.0"
    slot_v1.mkdir(parents=True)
    (slot_v1 / "labenv.manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "xas-plotter",
                "display_name": "XAS Plotter",
                "version": "1.0.0",
                "entry": {"type": "script", "target": "main.py", "cwd_policy": "caller"},
                "dependencies": ["demo-lib>=1.0,<2.0"],
                "github_repo": repo,
                "preserve_paths": ["legacy_calib.ini"],
                "healthcheck": {"args": ["--labenv-healthcheck"], "timeout_seconds": 3},
            }
        ),
        encoding="utf-8",
    )
    (slot_v1 / "main.py").write_text(
        "import json, sys\nprint(json.dumps({'version': '1.0.0'}))\n", encoding="utf-8"
    )
    (slot_v1 / "legacy_calib.ini").write_text("OFFSET=3.14159\n", encoding="utf-8")

    broker.bind_target(
        slot_v1,
        env_id="science-py312",
        sync_dependencies=True,
        extra_uv_args=uv_offline,
    )

    # Create isolated user config in app_data (must NEVER be touched by updates!).
    user_cfg = broker.paths.app_data_for("xas-plotter") / "config" / "user.json"
    user_cfg.write_text('{"beamline": "TLS-17C"}\n', encoding="utf-8")

    # Also bind a sibling app sharing science-py312 that constrains demo-lib<2.0.
    sibling_py = tmp_path / "sibling_tool.py"
    sibling_py.write_text("print('sibling')\n", encoding="utf-8")
    broker.bind_target(
        sibling_py,
        env_id="science-py312",
        app_id="sibling-tool",
        extra_dependencies=["demo-lib>=1.0,<2.0"],
        sync_dependencies=True,
        extra_uv_args=uv_offline,
    )

    # ---- A. Tampered SHA-256 check MUST abort and wipe staging ----
    zip_v110 = _make_app_release_zip(
        app_id="xas-plotter",
        version="1.1.0",
        dependencies=["demo-lib>=1.0,<2.0", "ext-addon>=1.0"],
        github_repo=repo,
        preserve_paths=["legacy_calib.ini"],
        wrap_dir="xas-plotter-v1.1.0",
    )
    transport.register_release(
        repo,
        tag="v1.1.0",
        body="- Added ext-addon support",
        assets=[("xas-plotter-v1.1.0-any.zip", zip_v110, False)],
        etag='"etag-110-bad"',
        corrupt_checksums_txt=True,
    )
    check_bad = broker.updater.check_update("app", "xas-plotter", force=True)

    # Refuses download without explicit consent!
    with pytest.raises(UpdateConsentRequiredError):
        broker.updater.stage_and_inspect_update(check_bad, download_consent=False)

    # Tampered checksums.txt MUST raise ChecksumVerificationError and clean staging.
    with pytest.raises(ChecksumVerificationError):
        broker.updater.stage_and_inspect_update(
            check_bad, download_consent=True, extra_uv_args=uv_offline
        )
    assert list(broker.paths.staging_dir.iterdir()) == []

    # Missing checksums.txt MUST raise ChecksumMissingError under default settings.
    transport.register_release(
        repo,
        tag="v1.1.0",
        body="- Missing checksums test",
        assets=[("xas-plotter-v1.1.0-any.zip", zip_v110, False)],
        etag='"etag-110-nocs"',
        include_checksums_txt=False,
    )
    check_nocs = broker.updater.check_update("app", "xas-plotter", force=True)
    with pytest.raises(ChecksumMissingError):
        broker.updater.stage_and_inspect_update(
            check_nocs, download_consent=True, extra_uv_args=uv_offline
        )

    # ---- B. Valid v1.1.0 release: adds new dependency ext-addon>=1.0 ----
    transport.register_release(
        repo,
        tag="v1.1.0",
        body="- Added ext-addon dependency",
        assets=[("xas-plotter-v1.1.0-any.zip", zip_v110, False)],
        etag='"etag-110-ok"',
        include_checksums_txt=True,
    )
    check_v110 = broker.updater.check_update("app", "xas-plotter", force=True)
    proposal_v110 = broker.updater.stage_and_inspect_update(
        check_v110, download_consent=True, extra_uv_args=uv_offline
    )
    assert proposal_v110.sha256_verified is True
    assert proposal_v110.has_dependency_conflict is False
    assert proposal_v110.has_dependency_changes is True
    assert proposal_v110.dependency_plan is not None
    assert any(c.normalized_name == "ext-addon" and c.action == "added" for c in proposal_v110.dependency_plan.changes)

    # Verify download used private API URL with Accept: application/octet-stream!
    dl_calls = [c for c in transport.calls if c[0] == "DOWNLOAD"]
    assert dl_calls[-1][1].startswith("https://api.github.com/repos/")
    assert dl_calls[-1][2]["Accept"] == "application/octet-stream"

    # Must refuse apply without consent or without approve_dependency_changes=True!
    with pytest.raises(UpdateConsentRequiredError):
        broker.updater.apply_staged_update(proposal_v110, consent=None, extra_uv_args=uv_offline)
    with pytest.raises(UpdateConsentRequiredError):
        broker.updater.apply_staged_update(
            proposal_v110,
            consent=UpdateConsent(tx_id=proposal_v110.tx_id, approved=True, approve_dependency_changes=False),
            extra_uv_args=uv_offline,
        )

    # Approve update + new dependency transfer -> pure pointer switch (ZERO symlinks/junctions!).
    apply_v110 = broker.updater.apply_staged_update(
        proposal_v110,
        consent=UpdateConsent(
            tx_id=proposal_v110.tx_id,
            approved=True,
            approve_dependency_changes=True,
            approve_dependency_drift=False,
        ),
        extra_uv_args=uv_offline,
    )
    assert apply_v110.new_version == "1.1.0"
    assert apply_v110.healthcheck_passed is True
    assert apply_v110.dependency_changes_applied >= 1
    assert not apply_v110.active_slot.is_symlink()
    # Zero symlinks anywhere inside apps/xas-plotter!
    for p in (broker.paths.apps_dir / "xas-plotter").rglob("*"):
        assert not p.is_symlink()

    # Legacy preserve_paths copied & isolated user config completely untouched!
    assert (apply_v110.active_slot / "legacy_calib.ini").read_text(encoding="utf-8") == "OFFSET=3.14159\n"
    assert user_cfg.read_text(encoding="utf-8") == '{"beamline": "TLS-17C"}\n'

    # Launching xas-plotter now executes v1.1.0 with ext-addon installed in venv!
    run_110 = broker.run_app("xas-plotter", caller_cwd=tmp_path)
    assert run_110.returncode == 0
    payload_110 = json.loads(run_110.stdout.strip())
    assert payload_110["version"] == "1.1.0"
    assert payload_110["extras"]["ext_addon"] == "1.0.0"

    # ---- C. Dependency Conflict in v2.0.0 MUST be exposed in proposal & BLOCKED ----
    zip_v200_conflict = _make_app_release_zip(
        app_id="xas-plotter",
        version="2.0.0",
        dependencies=["ext-breaking>=1.0"],
        github_repo=repo,
    )
    transport.register_release(
        repo,
        tag="v2.0.0",
        body="Breaking v2 requiring demo-lib>=2.0",
        assets=[("xas-plotter-v2.0.0-any.zip", zip_v200_conflict, False)],
        etag='"etag-200"',
    )
    check_v200 = broker.updater.check_update("app", "xas-plotter", force=True)
    proposal_v200 = broker.updater.stage_and_inspect_update(
        check_v200, download_consent=True, extra_uv_args=uv_offline
    )
    assert proposal_v200.has_dependency_conflict is True
    assert proposal_v200.dependency_conflict_report is not None
    assert "sibling-tool" in proposal_v200.dependency_conflict_report

    with pytest.raises(DependencyConflictError):
        broker.updater.apply_staged_update(
            proposal_v200,
            consent=UpdateConsent(
                tx_id=proposal_v200.tx_id,
                approved=True,
                approve_dependency_changes=True,
                approve_dependency_drift=True,
            ),
            extra_uv_args=uv_offline,
        )
    broker.updater.discard_staged_update(proposal_v200)
    # Live app is still 1.1.0 untouched!
    assert broker.registry.get_app("xas-plotter").installed_version == "1.1.0"

    # ---- D. Tier 3 Healthcheck Failure -> Automatic Rollback ----
    zip_v120_broken = _make_app_release_zip(
        app_id="xas-plotter",
        version="1.2.0",
        dependencies=["demo-lib>=1.0,<2.0", "ext-addon>=1.0"],
        github_repo=repo,
        healthcheck_ok=False,
    )
    transport.register_release(
        repo,
        tag="v1.2.0",
        body="Broken release failing healthcheck",
        assets=[("xas-plotter-v1.2.0-any.zip", zip_v120_broken, False)],
        etag='"etag-120-broken"',
    )
    check_v120 = broker.updater.check_update("app", "xas-plotter", force=True)
    proposal_v120 = broker.updater.stage_and_inspect_update(
        check_v120, download_consent=True, extra_uv_args=uv_offline
    )
    with pytest.raises(UpdateHealthcheckError) as hc_exc:
        broker.updater.apply_staged_update(
            proposal_v120,
            consent=UpdateConsent(tx_id=proposal_v120.tx_id, approved=True),
            extra_uv_args=uv_offline,
        )
    assert hc_exc.value.rolled_back is True
    assert broker.registry.get_app("xas-plotter").installed_version == "1.1.0"

    # ---- E. Deferred Old-Slot Pruning when ActiveProcessTracker sees running slot ----
    # Clean up the failed 1.2.0 directory so retention slots are purely [1.0.0, 1.1.0] -> add 1.3.0.
    failed_120 = broker.paths.app_releases_dir("xas-plotter") / "1.2.0"
    if failed_120.exists():
        import shutil
        shutil.rmtree(failed_120)

    # Ensure distinct mtime ordering: 1.0.0 < 1.1.0 < 1.3.0.
    time.sleep(0.02)
    zip_v130 = _make_app_release_zip(
        app_id="xas-plotter",
        version="1.3.0",
        dependencies=["demo-lib>=1.0,<2.0", "ext-addon>=1.0"],
        github_repo=repo,
    )
    transport.register_release(
        repo,
        tag="v1.3.0",
        body="Healthy v1.3.0",
        assets=[("xas-plotter-v1.3.0-any.zip", zip_v130, False)],
        etag='"etag-130"',
    )
    check_v130 = broker.updater.check_update("app", "xas-plotter", force=True)
    proposal_v130 = broker.updater.stage_and_inspect_update(
        check_v130, download_consent=True, extra_uv_args=uv_offline
    )

    # Hold an active process lock specifically on old slot 1.0.0 during the upgrade!
    with broker.active_processes.track("xas-plotter", slot_path=slot_v1, token="still_open"):
        apply_v130 = broker.updater.apply_staged_update(
            proposal_v130,
            consent=UpdateConsent(tx_id=proposal_v130.tx_id, approved=True),
            extra_uv_args=uv_offline,
        )
        assert slot_v1.exists()  # MUST NOT be deleted while active!
        assert slot_v1.resolve() in apply_v130.deferred_cleanups
        assert any("Deferred cleanup" in w for w in apply_v130.warnings)

    # Once active process exits, pruning cleans slot_v1 cleanly!
    pruned, deferred, _ = broker.updater.prune_old_slots(
        "app",
        "xas-plotter",
        active_slot=apply_v130.active_slot,
        previous_slot=apply_v130.previous_slot,
    )
    assert slot_v1.resolve() in pruned
    assert deferred == ()
    assert not slot_v1.exists()

    # ---- F. Manual Atomic Pure-Pointer Rollback 1.3.0 -> 1.1.0 ----
    rb_res = broker.updater.rollback_update("app", "xas-plotter")
    assert rb_res.new_version == "1.1.0"
    assert broker.registry.get_app("xas-plotter").installed_version == "1.1.0"


# ----------------------------------------------------------------------
# 4. Extension Update, Manager Self-Update Helper & SQLite v1 -> v2 Migration
# ----------------------------------------------------------------------

def test_extension_update_and_manager_self_update_helper_rollback(
    tmp_path: Path,
    offline_wheelhouse: Path,
) -> None:
    uv_offline = ["--no-index", "--find-links", str(offline_wheelhouse)]
    transport = MockGitHubTransport()
    gh = GitHubReleaseClient(transport=transport)
    broker = LabEnvBroker(data_root=tmp_path / "data", github_client=gh)
    broker.create_environment("ext-env", python="3.12")

    # Bind parent app + extension v0.1.0.
    parent_py = tmp_path / "parent.py"
    parent_py.write_text("print('parent')\n", encoding="utf-8")
    broker.bind_target(parent_py, env_id="ext-env", app_id="xas-plotter")

    ext_v01 = broker.paths.extension_releases_dir("xas-ext-feff") / "0.1.0"
    ext_v01.mkdir(parents=True)
    (ext_v01 / "labenv.ext.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "ext_id": "xas-ext-feff",
                "parent_app_id": "xas-plotter",
                "display_name": "FEFF Extension",
                "version": "0.1.0",
                "entry_target": "plugin.py",
                "dependencies": ["demo-lib>=1.0,<1.5"],
                "github_repo": "my-lab/xas-ext-feff",
            }
        ),
        encoding="utf-8",
    )
    (ext_v01 / "plugin.py").write_text("VER='0.1.0'\n", encoding="utf-8")
    broker.bind_extension(ext_v01, sync_dependencies=True, extra_uv_args=uv_offline)

    # Publish extension v0.2.0 requiring demo-lib>=1.5,<2.0 (triggers version drift gate!).
    ext_zip_02 = _make_zip_bytes(
        {
            "labenv.ext.json": json.dumps(
                {
                    "schema_version": 1,
                    "ext_id": "xas-ext-feff",
                    "parent_app_id": "xas-plotter",
                    "display_name": "FEFF Extension",
                    "version": "0.2.0",
                    "entry_target": "plugin.py",
                    "dependencies": ["demo-lib>=1.5,<2.0"],
                    "github_repo": "my-lab/xas-ext-feff",
                }
            ),
            "plugin.py": "VER='0.2.0'\n",
        }
    )
    transport.register_release(
        "my-lab/xas-ext-feff",
        tag="v0.2.0",
        body="Upgrade demo-lib to 1.5",
        assets=[("xas-ext-feff-v0.2.0-any.zip", ext_zip_02, False)],
    )
    ext_check = broker.updater.check_update("extension", "xas-ext-feff")
    ext_prop = broker.updater.stage_and_inspect_update(
        ext_check, download_consent=True, extra_uv_args=uv_offline
    )
    assert ext_prop.has_dependency_drift is True

    # Must block drift unless approve_dependency_drift=True!
    with pytest.raises(VersionDriftConfirmationRequired):
        broker.updater.apply_staged_update(
            ext_prop,
            consent=UpdateConsent(
                tx_id=ext_prop.tx_id,
                approved=True,
                approve_dependency_changes=True,
                approve_dependency_drift=False,
            ),
            extra_uv_args=uv_offline,
        )

    ext_applied = broker.updater.apply_staged_update(
        ext_prop,
        consent=UpdateConsent(
            tx_id=ext_prop.tx_id,
            approved=True,
            approve_dependency_changes=True,
            approve_dependency_drift=True,
        ),
        extra_uv_args=uv_offline,
    )
    assert ext_applied.new_version == "0.2.0"
    assert broker.registry.get_extension("xas-ext-feff").installed_version == "0.2.0"

    ext_rb = broker.updater.rollback_update("extension", "xas-ext-feff")
    assert ext_rb.new_version == "0.1.0"

    # ---- Manager Update + Detached self_update_helper.py (Passing & Auto-Rollback) ----
    mgr_zip = _make_zip_bytes({"README.txt": "LabEnv 99.0.0\n"})
    transport.register_release(
        "my-lab/labenv",
        tag="v99.0.0",
        body="LabEnv 99.0.0 release",
        assets=[("labenv-manager-v99.0.0-any.zip", mgr_zip, False)],
    )
    mgr_check = broker.updater.check_update(
        "manager", "labenv-manager", github_repo="my-lab/labenv"
    )
    assert mgr_check.status == "update_available"
    mgr_prop = broker.updater.stage_and_inspect_update(mgr_check, download_consent=True)
    mgr_applied = broker.updater.apply_staged_update(
        mgr_prop, consent=UpdateConsent(tx_id=mgr_prop.tx_id, approved=True)
    )
    assert broker.paths.manager_active_slot_json.is_file()
    ptr_data = json.loads(broker.paths.manager_active_slot_json.read_text(encoding="utf-8"))
    assert ptr_data["active_version"] == "99.0.0"
    assert Path(ptr_data["active_slot"]) == mgr_applied.active_slot

    # Test detached helper script directly: passing healthcheck -> switches to 0.3.0.
    helper_script = Path(__import__("labenv.core.self_update_helper", fromlist=["x"]).__file__)
    slot_03 = broker.paths.manager_releases_dir / "0.3.0"
    slot_03.mkdir(parents=True)
    res_ok = subprocess.run(
        [
            sys.executable,
            str(helper_script),
            "--pointer-file",
            str(broker.paths.manager_active_slot_json),
            "--new-slot",
            str(slot_03),
            "--new-version",
            "0.3.0",
            "--healthcheck-cmd-json",
            json.dumps([sys.executable, "-c", "print('healthy')"]),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode == 0, res_ok.stderr
    assert json.loads(broker.paths.manager_active_slot_json.read_text(encoding="utf-8"))["active_version"] == "0.3.0"

    # Failing healthcheck -> detached helper automatically rolls back pointer to 0.3.0!
    slot_04_bad = broker.paths.manager_releases_dir / "0.4.0"
    slot_04_bad.mkdir(parents=True)
    res_fail = subprocess.run(
        [
            sys.executable,
            str(helper_script),
            "--pointer-file",
            str(broker.paths.manager_active_slot_json),
            "--new-slot",
            str(slot_04_bad),
            "--new-version",
            "0.4.0",
            "--healthcheck-cmd-json",
            json.dumps([sys.executable, "-c", "raise SystemExit(1)"]),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fail.returncode == 3
    reverted = json.loads(broker.paths.manager_active_slot_json.read_text(encoding="utf-8"))
    assert reverted["active_version"] == "0.3.0"
    assert "rolled_back_at" in reverted


def test_sqlite_schema_v1_migrates_seamlessly_to_v2(tmp_path: Path) -> None:
    """Existing Stage 3.1 v1 registry.db upgrades cleanly to v2 without losing rows."""
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE update_cache (
            target_type     TEXT NOT NULL,
            target_id       TEXT NOT NULL,
            github_repo     TEXT NOT NULL,
            etag            TEXT,
            latest_version  TEXT,
            release_notes   TEXT,
            asset_url       TEXT,
            asset_sha256    TEXT,
            checked_at      TEXT NOT NULL,
            PRIMARY KEY (target_type, target_id)
        );
        PRAGMA user_version = 1;
        """
    )
    conn.close()

    reg = Registry(db_path)
    rec = reg.upsert_update_cache(
        target_type="app",
        target_id="xas-plotter",
        github_repo="my-lab/xas-plotter",
        etag='"e1"',
        latest_version="1.0.0",
        release_notes="init",
        asset_url=None,
        asset_sha256=None,
        release_meta={"tag_name": "v1.0.0"},
    )
    assert rec.etag == '"e1"'
    loaded = reg.get_update_cache("app", "xas-plotter")
    assert loaded is not None
    assert loaded[1] == {"tag_name": "v1.0.0"}
