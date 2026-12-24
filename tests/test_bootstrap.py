"""Unit tests for zero-setup cross-platform dependency bootstrapping (src/bootstrap.py & run.py)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import bootstrap


class TestBootstrap(unittest.TestCase):
    def test_get_venv_python_per_platform(self) -> None:
        root = Path("/tmp/fake_repo")
        win_py = bootstrap.get_venv_python(root, platform_name="win32")
        self.assertTrue(str(win_py).endswith(os.path.join(".venv", "Scripts", "python.exe")))

        mac_py = bootstrap.get_venv_python(root, platform_name="darwin")
        self.assertTrue(str(mac_py).endswith(os.path.join(".venv", "bin", "python3")))

        lin_py = bootstrap.get_venv_python(root, platform_name="linux")
        self.assertTrue(str(lin_py).endswith(os.path.join(".venv", "bin", "python3")))

    def test_fast_path_returns_false_when_all_deps_present(self) -> None:
        self.assertEqual(bootstrap.find_missing_packages(("json", "pathlib")), [])
        self.assertFalse(bootstrap.ensure_dependencies(required=("json", "pathlib")))

    def test_no_bootstrap_env_raises_clear_error(self) -> None:
        with mock.patch.dict(os.environ, {bootstrap.ENV_NO_BOOTSTRAP: "1"}, clear=False):
            with self.assertRaises(RuntimeError) as ctx:
                bootstrap.ensure_dependencies(required=("definitely_nonexistent_pkg_xyz",))
            self.assertIn("definitely_nonexistent_pkg_xyz", str(ctx.exception))
            self.assertIn(bootstrap.ENV_NO_BOOTSTRAP, str(ctx.exception))

    def test_loop_guard_prevents_infinite_reexec(self) -> None:
        with mock.patch.dict(os.environ, {bootstrap.ENV_BOOTSTRAPPED: "1"}, clear=False):
            os.environ.pop(bootstrap.ENV_NO_BOOTSTRAP, None)
            with self.assertRaises(RuntimeError) as ctx:
                bootstrap.ensure_dependencies(required=("definitely_nonexistent_pkg_xyz",))
            self.assertIn("still missing", str(ctx.exception))

    def test_reexec_invokes_venv_python_when_missing_in_host(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_root = Path(td)
            venv_py = fake_root / ".venv" / "bin" / "python3"
            venv_py.parent.mkdir(parents=True, exist_ok=True)
            venv_py.write_text("#!/bin/sh\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch("src.bootstrap.sys.platform", "darwin"), \
                 mock.patch("src.bootstrap._venv_has_packages", return_value=True), \
                 mock.patch("src.bootstrap.os.execve") as mock_execve:
                os.environ.pop(bootstrap.ENV_BOOTSTRAPPED, None)
                os.environ.pop(bootstrap.ENV_NO_BOOTSTRAP, None)
                bootstrap.ensure_dependencies(
                    repo_root=fake_root,
                    reexec_argv=["-m", "src.pilot_runner", "doctor"],
                    required=("definitely_nonexistent_pkg_xyz",),
                )
                mock_execve.assert_called_once()
                called_py, called_cmd, called_env = mock_execve.call_args[0]
                self.assertEqual(Path(called_py).resolve(), venv_py.resolve())
                self.assertEqual(called_cmd[1:], ["-m", "src.pilot_runner", "doctor"])
                self.assertEqual(called_env[bootstrap.ENV_BOOTSTRAPPED], "1")


if __name__ == "__main__":
    unittest.main()
