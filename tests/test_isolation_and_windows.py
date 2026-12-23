"""Tests for physical self-isolation, core/UI decoupling, and Windows-first primitives."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from unittest import mock

import pytest

from labenv.core.config import Settings, atomic_write_text
from labenv.core.errors import ResourceBusyError, SelfIsolationError
from labenv.core.locks import ActiveProcessTracker, ResourceLockManager
from labenv.core.paths import (
    assert_isolated_from_self_runtime,
    path_comparison_key,
    strip_win_long_prefix,
    to_os_long_path,
    venv_bin_dir,
    venv_python_path,
)
from labenv.core.process_runner import (
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    _JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    WindowsJobObject,
)


def test_core_and_cli_never_import_qt() -> None:
    """Core engine and CLI broker must remain 100% zero-Qt even when labenv[gui] is installed."""
    import subprocess

    code = (
        "import sys\n"
        "import labenv.cli\n"
        "import labenv.core.broker\n"
        "import labenv.core.registry\n"
        "import labenv.core.resolver\n"
        "import labenv.core.updater\n"
        "qt_mods = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt6', 'shiboken6'))]\n"
        "assert not qt_mods, f'Unexpected Qt imports in core/CLI: {qt_mods}'\n"
        "print('ZERO_QT_OK')\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "ZERO_QT_OK" in res.stdout


def test_self_isolation_blocks_own_runtime_and_base_prefix(tmp_path: Path) -> None:
    """LabEnv must reject managing its own runtime prefix, nested paths, or base Python."""
    with pytest.raises(SelfIsolationError):
        assert_isolated_from_self_runtime(Path(sys.prefix))

    with pytest.raises(SelfIsolationError):
        assert_isolated_from_self_runtime(Path(sys.prefix) / "nested-env")

    with pytest.raises(SelfIsolationError):
        assert_isolated_from_self_runtime(Path(sys.prefix).parent)

    with pytest.raises(SelfIsolationError):
        assert_isolated_from_self_runtime(Path(sys.base_prefix))

    # A physically separate directory is permitted.
    isolated = tmp_path / "managed-env"
    assert assert_isolated_from_self_runtime(isolated) == isolated.resolve()


def test_self_isolation_blocks_system_site_packages_cfg(tmp_path: Path) -> None:
    """Venvs with include-system-site-packages = true violate physical isolation."""
    bad_venv = tmp_path / "leaky-venv"
    bad_venv.mkdir()
    (bad_venv / "pyvenv.cfg").write_text(
        "home = /usr/bin\ninclude-system-site-packages = true\n",
        encoding="utf-8",
    )
    with pytest.raises(SelfIsolationError, match="include-system-site-packages"):
        assert_isolated_from_self_runtime(bad_venv)


def test_self_isolation_blocks_shared_site_packages_symlink(tmp_path: Path) -> None:
    """A venv whose site-packages overlaps LabEnv's site-packages must be rejected."""
    fake_self_sp = tmp_path / "manager_runtime" / "site-packages"
    fake_self_sp.mkdir(parents=True)

    sneaky_venv = tmp_path / "sneaky_venv"
    sp_parent = sneaky_venv / "Lib"
    sp_parent.mkdir(parents=True)
    (sp_parent / "site-packages").symlink_to(fake_self_sp, target_is_directory=True)

    with pytest.raises(SelfIsolationError, match="shares site-packages"):
        assert_isolated_from_self_runtime(
            sneaky_venv, extra_forbidden_site_packages=[fake_self_sp]
        )


def test_windows_long_path_and_canonical_key_normalization() -> None:
    short_win = r"C:\Lab\xas-plotter\main.py"
    assert to_os_long_path(short_win, is_windows=True) == short_win

    long_segment = "experiment_folder_" + "a" * 230
    long_win = rf"C:\Users\Lab\{long_segment}\main.py"
    extended = to_os_long_path(long_win, is_windows=True)
    assert extended.startswith("\\\\?\\C:\\")
    assert strip_win_long_prefix(extended) == long_win

    long_unc = rf"\\lab-nas\spectroscopy\{long_segment}\main.py"
    extended_unc = to_os_long_path(long_unc, is_windows=True)
    assert extended_unc.startswith("\\\\?\\UNC\\lab-nas\\")
    assert strip_win_long_prefix(extended_unc) == long_unc

    # POSIX leaves long paths unmodified.
    assert to_os_long_path("/" + "a" * 260, is_windows=False) == "/" + "a" * 260

    # Windows comparison key folds case and trailing slashes.
    k1 = path_comparison_key(r"C:\Lab\Tools\XAS-Plotter\\", is_windows=True)
    k2 = path_comparison_key("c:/lab/tools/xas-plotter", is_windows=True)
    assert k1 == k2

    # Platform-specific venv interpreter paths.
    root = Path("env_root")
    assert venv_bin_dir(root, is_windows=True) == root / "Scripts"
    assert venv_python_path(root, is_windows=True) == root / "Scripts" / "python.exe"
    assert venv_bin_dir(root, is_windows=False) == root / "bin"
    assert venv_python_path(root, is_windows=False) == root / "bin" / "python"


def test_windows_job_object_struct_and_context_safety() -> None:
    """Verify Windows Job Object extended limit struct layout & non-Windows no-op safety."""
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    assert ctypes.sizeof(info) >= 112
    assert info.BasicLimitInformation.LimitFlags == 0x2000

    with WindowsJobObject() as job:
        if sys.platform != "win32":
            assert job.is_active is False


def test_atomic_write_retries_transient_windows_permission_error(tmp_path: Path) -> None:
    target = tmp_path / "settings.json"
    real_replace = __import__("os").replace
    attempts = {"count": 0}

    def flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("Simulated Windows AV transient lock")
        return real_replace(src, dst)

    with mock.patch("labenv.core.config.os.replace", side_effect=flaky_replace):
        atomic_write_text(target, '{"ok": true}\n', retries=5, retry_delay=0.005)

    assert attempts["count"] == 3
    assert target.read_text(encoding="utf-8") == '{"ok": true}\n'

    s = Settings(theme="dark", retain_rollback_versions=3)
    s.save(target)
    reloaded = Settings.load(target)
    assert reloaded.theme == "dark"
    assert reloaded.retain_rollback_versions == 3


def test_advisory_locks_and_active_process_tracker(tmp_path: Path) -> None:
    locks = ResourceLockManager(tmp_path / "locks", default_timeout=0.1)
    tracker = ActiveProcessTracker(tmp_path / "locks")

    assert locks.is_env_locked("env-a") is False
    with locks.env_lock("env-a"):
        assert locks.is_env_locked("env-a") is True
        with pytest.raises(ResourceBusyError):
            with locks.env_lock("env-a", timeout=0.05):
                pass
    assert locks.is_env_locked("env-a") is False

    assert tracker.is_app_running("xas-plotter") is False
    with tracker.track("xas-plotter", token="run1"):
        assert tracker.is_app_running("xas-plotter") is True
        assert tracker.active_instance_count("xas-plotter") == 1
    assert tracker.is_app_running("xas-plotter") is False
