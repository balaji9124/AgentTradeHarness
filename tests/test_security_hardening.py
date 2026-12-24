"""Unit tests for OS-native external secure storage, graceful secret handling, and Playbook 03 portfolio grounding."""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import secure_store
from src.dashboard import ControlCenterController


class TestSecureStore(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = os.environ.get("NSE_ADVISOR_DATA_DIR")
        self.tmp = Path(tempfile.mkdtemp(prefix="nse_sec_test_"))
        self.sec_dir = self.tmp / "secure_app_data"
        os.environ["NSE_ADVISOR_DATA_DIR"] = str(self.sec_dir)

    def tearDown(self) -> None:
        if self._orig_env is None:
            os.environ.pop("NSE_ADVISOR_DATA_DIR", None)
        else:
            os.environ["NSE_ADVISOR_DATA_DIR"] = self._orig_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_os_native_paths_per_platform(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NSE_ADVISOR_DATA_DIR", None)
            with mock.patch("src.secure_store.sys.platform", "darwin"):
                p = secure_store.get_secure_data_dir()
                self.assertEqual(p, Path.home() / "Library" / "Application Support" / "nse-paper-trader")
            with mock.patch("src.secure_store.sys.platform", "win32"), mock.patch.dict(
                os.environ, {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"}
            ):
                p = secure_store.get_secure_data_dir()
                self.assertTrue(str(p).endswith("nse-paper-trader"))
                self.assertIn("AppData", str(p))
            with mock.patch("src.secure_store.sys.platform", "linux"), mock.patch.dict(
                os.environ, {"XDG_DATA_HOME": "/tmp/xdg_test"}
            ):
                p = secure_store.get_secure_data_dir()
                self.assertEqual(p, Path("/tmp/xdg_test") / "nse-paper-trader")

    def test_missing_and_corrupted_files_handled_gracefully(self) -> None:
        missing = self.sec_dir / "does_not_exist.json"
        self.assertEqual(secure_store.safe_read_json(missing, default={"ok": False}), {"ok": False})

        self.sec_dir.mkdir(parents=True, exist_ok=True)
        corrupt = self.sec_dir / "corrupt.json"
        corrupt.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(secure_store.safe_read_json(corrupt, default={}), {})

    def test_atomic_write_permissions_and_agile_update(self) -> None:
        target = self.sec_dir / "creds.json"
        secure_store.atomic_write_json(target, {"api_key": "k1", "token": "t1"})
        self.assertTrue(target.exists())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.sec_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

        # Partial update should preserve untouched keys and remove None keys
        updated = secure_store.update_secret_json(target, {"token": "t2", "user_id": "U1", "api_key": None})
        self.assertEqual(updated, {"token": "t2", "user_id": "U1"})
        reloaded = secure_store.safe_read_json(target, default={})
        self.assertEqual(reloaded, {"token": "t2", "user_id": "U1"})

        # Delete cleanly (returns True when deleted, False when already absent)
        self.assertTrue(secure_store.delete_secret_file(target))
        self.assertFalse(target.exists())
        self.assertFalse(secure_store.delete_secret_file(target))

    def test_transparent_legacy_migration(self) -> None:
        fake_repo = self.tmp / "repo"
        legacy_file = fake_repo / "state" / ".telegram_session.json"
        legacy_file.parent.mkdir(parents=True, exist_ok=True)
        legacy_file.write_text(json.dumps({"bot_token": "tok_abc", "chat_id": "12345"}), encoding="utf-8")

        resolved = secure_store.resolve_secret_path(
            "telegram_session.json",
            base_dir=fake_repo,
            legacy_rel="state/.telegram_session.json",
        )
        self.assertEqual(resolved, self.sec_dir / "telegram_session.json")
        self.assertTrue(resolved.exists())
        self.assertFalse(legacy_file.exists())
        self.assertEqual(secure_store.safe_read_json(resolved), {"bot_token": "tok_abc", "chat_id": "12345"})


class TestPlaybook03PortfolioGrounding(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = os.environ.get("NSE_ADVISOR_DATA_DIR")
        self.tmp = Path(tempfile.mkdtemp(prefix="nse_pb03_test_"))
        self.sec_dir = self.tmp / "secure_data"
        os.environ["NSE_ADVISOR_DATA_DIR"] = str(self.sec_dir)

        repo_cfg = Path(__file__).resolve().parent.parent / "config.yaml"
        self.cfg_path = self.tmp / "config.yaml"
        shutil.copy2(repo_cfg, self.cfg_path)
        (self.tmp / "state").mkdir(exist_ok=True)
        (self.tmp / "logs").mkdir(exist_ok=True)
        self.ctrl = ControlCenterController(self.cfg_path, offline_demo=True)

    def tearDown(self) -> None:
        if self._orig_env is None:
            os.environ.pop("NSE_ADVISOR_DATA_DIR", None)
        else:
            os.environ["NSE_ADVISOR_DATA_DIR"] = self._orig_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_playbook03_uses_synced_tickertape_portfolio_not_watchlist(self) -> None:
        csv_text = (
            "Symbol,Qty,Avg Cost,LTP,Sector\n"
            "TRENT,10,5000,6000,Consumer\n"
            "BEL,100,250,300,Defence\n"
            "HAL,15,4000,4500,Defence\n"
        )
        imp = self.ctrl.import_portfolio_holdings_csv(csv_text)
        self.assertTrue(imp.get("ok"))
        self.assertTrue((self.sec_dir / "tickertape_portfolio.json").exists())
        self.assertFalse((self.tmp / "state" / "tickertape_portfolio.json").exists())

        res = self.ctrl.run_playbook_ui(
            "bridgewater_risk",
            {"holdings_text": "", "total_value_inr": 500000, "use_llm": False},
        )
        self.assertTrue(res.get("ok"))
        self.assertIn("Synced Tickertape", res.get("portfolio_source", ""))
        resolved_holdings = res.get("resolved_holdings_text", "")
        for sym in ("TRENT", "BEL", "HAL"):
            self.assertIn(sym, resolved_holdings)
        for unrelated in ("RELIANCE", "HDFCBANK", "TCS", "INFY"):
            self.assertNotIn(unrelated, resolved_holdings)
        self.assertAlmostEqual(float(res.get("resolved_total_value_inr", 0)), 157500.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
