"""Unit tests for multi-provider AI Analyst support (Local AI Server, OpenAI, Anthropic Claude, xAI Grok, Google Gemini, Custom) and vendor-neutral UI labeling."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from src.dashboard import HTML_UI
from src.llm_brain import (
    LLM_PROVIDERS,
    LocalLLMBrain,
    infer_llm_provider,
    load_llm_api_token,
    save_llm_api_token,
)


class _DummyHTTPResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestMultiProviderLLM(unittest.TestCase):
    def test_infer_llm_provider(self):
        self.assertEqual(infer_llm_provider({"provider": "anthropic"}), "anthropic")
        self.assertEqual(infer_llm_provider({"base_url": "https://api.openai.com/v1"}), "openai")
        self.assertEqual(infer_llm_provider({"base_url": "https://api.anthropic.com/v1"}), "anthropic")
        self.assertEqual(infer_llm_provider({"base_url": "https://api.x.ai/v1"}), "xai")
        self.assertEqual(
            infer_llm_provider({"base_url": "https://generativelanguage.googleapis.com/v1beta/openai"}),
            "gemini",
        )
        self.assertEqual(infer_llm_provider({"base_url": "http://localhost:1234/v1"}), "local")
        self.assertEqual(infer_llm_provider({"base_url": "https://openrouter.ai/api/v1"}), "custom")

    def test_per_provider_token_isolation_and_backwards_compat(self):
        with tempfile.TemporaryDirectory() as td:
            tok_file = Path(td) / ".llm_token.json"
            with mock.patch("src.llm_brain.resolve_llm_token_path", return_value=tok_file), mock.patch.dict(
                os.environ, {}, clear=True
            ):
                save_llm_api_token(tok_file, "local-secret-1", provider="local")
                save_llm_api_token(tok_file, "sk-openai-123", provider="openai")
                save_llm_api_token(tok_file, "sk-ant-456", provider="anthropic")
                save_llm_api_token(tok_file, "xai-789", provider="xai")

                self.assertEqual(load_llm_api_token({"provider": "local"}), "local-secret-1")
                self.assertEqual(load_llm_api_token({"provider": "openai"}), "sk-openai-123")
                self.assertEqual(load_llm_api_token({"provider": "anthropic"}), "sk-ant-456")
                self.assertEqual(load_llm_api_token({"provider": "xai"}), "xai-789")
                # Gemini key was never saved -> must NOT bleed local/openai key
                self.assertEqual(load_llm_api_token({"provider": "gemini"}), "")

    def test_anthropic_native_messages_adapter(self):
        captured = {}

        def fake_urlopen(req, timeout=60.0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _DummyHTTPResp(
                {"content": [{"type": "text", "text": '{"action":"APPROVE","rationale":"Clean setup"}'}]}
            )

        brain = LocalLLMBrain(
            {
                "enabled": True,
                "provider": "anthropic",
                "model": "claude-sonnet-4-20250514",
                "api_key": "sk-ant-test",
            }
        )
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            reply = brain._chat(
                [
                    {"role": "system", "content": "You are an NSE analyst."},
                    {"role": "user", "content": "Analyze INFY."},
                ]
            )
        self.assertIn("APPROVE", reply)
        self.assertTrue(captured["url"].endswith("/messages"))
        self.assertEqual(captured["headers"].get("x-api-key"), "sk-ant-test")
        self.assertEqual(captured["headers"].get("anthropic-version"), "2023-06-01")
        self.assertEqual(captured["body"].get("system"), "You are an NSE analyst.")
        self.assertEqual(captured["body"]["messages"], [{"role": "user", "content": "Analyze INFY."}])

    def test_openai_max_completion_tokens_fallback(self):
        seen_payloads = []

        def fake_urlopen(req, timeout=60.0):
            body = json.loads(req.data.decode("utf-8"))
            seen_payloads.append(body)
            if "max_tokens" in body:
                raise urllib.error.HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(b'{"error":{"message":"Unsupported parameter: max_tokens. Use max_completion_tokens instead."}}'),
                )
            return _DummyHTTPResp({"choices": [{"message": {"content": "Fallback succeeded"}}]})

        brain = LocalLLMBrain(
            {
                "enabled": True,
                "provider": "openai",
                "model": "o3-mini",
                "api_key": "sk-openai-test",
            }
        )
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = brain._chat([{"role": "user", "content": "Hi"}])
        self.assertEqual(out, "Fallback succeeded")
        self.assertEqual(len(seen_payloads), 2)
        self.assertIn("max_tokens", seen_payloads[0])
        self.assertIn("max_completion_tokens", seen_payloads[1])
        self.assertNotIn("max_tokens", seen_payloads[1])

    def test_cloud_list_load_unload(self):
        brain = LocalLLMBrain(
            {
                "enabled": True,
                "provider": "xai",
                "model": "grok-3-mini",
                "api_key": "xai-test",
            }
        )
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_DummyHTTPResp({"data": [{"id": "grok-3-mini"}, {"id": "grok-3"}]}),
        ):
            info = brain.list_models_detailed()
        self.assertTrue(info["ok"])
        self.assertTrue(info["is_cloud"])
        self.assertEqual(info["provider"], "xai")
        self.assertTrue(any(m["id"] == "grok-3-mini" for m in info["models"]))

        load_res = brain.load_model("grok-3")
        self.assertTrue(load_res["ok"])
        self.assertTrue(load_res.get("cloud"))

        unload_res = brain.unload_model("grok-3")
        self.assertTrue(unload_res["ok"])
        self.assertTrue(unload_res.get("cloud"))

    def test_dashboard_ui_is_vendor_neutral_and_has_provider_picker(self):
        self.assertIn('id="cfg_llm_provider"', HTML_UI)
        self.assertIn("AI Analyst", HTML_UI)
        self.assertIn("Local AI Server", HTML_UI)
        self.assertIn("Anthropic Claude", HTML_UI)
        self.assertIn("xAI Grok", HTML_UI)
        self.assertNotIn("Bionic LLM", HTML_UI)
        self.assertNotIn("Bionic / LM Studio", HTML_UI)
        self.assertEqual(LLM_PROVIDERS["local"]["label"], "Local AI Server")


if __name__ == "__main__":
    unittest.main()
