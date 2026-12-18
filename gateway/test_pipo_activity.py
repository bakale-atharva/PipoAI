"""Unit tests for shadow max-route decision logging in gateway/pipo_activity.py."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pipo_activity


class TestPipoActivityShadow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.activity_file = Path(self.tmp.name) / "activity.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_shadow_fires_for_nemotron_openai_js_without_blocking(self):
        calls = []

        def fake_decide(state, questions, timeout=2.0, use=""):
            time.sleep(0.15)
            calls.append((state, list(questions["route"]["criteria"].keys()), use))
            return {"route": {"choice": "local_fast"}}

        async def run():
            logger = pipo_activity.PipoActivity()
            kwargs = {
                "litellm_call_id": "call-1",
                "litellm_params": {
                    "metadata": {"model_group": "nemotron"},
                    "proxy_server_request": {"headers": {"user-agent": "OpenAI/JS 4.80.0"}},
                    "api_base": "https://integrate.api.nvidia.com/v1",
                },
            }
            messages = [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "Hey max, say hi!"},
            ]
            t0 = time.perf_counter()
            await logger.async_log_pre_api_call("nemotron", messages, kwargs)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.05)

            # Give background executor task a moment to complete.
            await asyncio.sleep(0.25)

            # Non-nemotron or non-OpenAI/JS must not trigger decide.
            await logger.async_log_pre_api_call(
                "sched",
                messages,
                {
                    "litellm_call_id": "call-2",
                    "litellm_params": {
                        "metadata": {"model_group": "sched"},
                        "proxy_server_request": {"headers": {"user-agent": "OpenAI/JS 4.80.0"}},
                    },
                },
            )
            await logger.async_log_pre_api_call(
                "nemotron",
                messages,
                {
                    "litellm_call_id": "call-3",
                    "litellm_params": {
                        "metadata": {"model_group": "nemotron"},
                        "proxy_server_request": {"headers": {"user-agent": "python-httpx/0.27"}},
                    },
                },
            )
            await asyncio.sleep(0.05)

            # max's next tool step: a new call, same user message -> no second decision
            await logger.async_log_pre_api_call(
                "nemotron",
                messages + [{"role": "assistant", "content": "calling a tool"}],
                {**kwargs, "litellm_call_id": "call-4"},
            )
            await asyncio.sleep(0.25)

        with (
            patch.object(pipo_activity, "_DIR", Path(self.tmp.name)),
            patch.object(pipo_activity, "_FILE", self.activity_file),
            patch.object(pipo_activity.decide, "decide", side_effect=fake_decide),
        ):
            asyncio.run(run())

        self.assertEqual(len(calls), 1)
        state, options, use = calls[0]
        self.assertEqual(state, "Hey max, say hi!")
        self.assertEqual(options, ["local_fast", "cloud", "local_hard"])
        self.assertEqual(use, "max-route-shadow")


    def test_sync_hook_first_still_decides(self):
        """LiteLLM's proxy calls log_pre_api_call before async_log_pre_api_call for the same call."""
        calls = []
        kwargs = {
            "litellm_call_id": "call-sync",
            "litellm_params": {
                "metadata": {"model_group": "nemotron"},
                "proxy_server_request": {"headers": {"user-agent": "OpenAI/JS 4.80.0"}},
            },
        }
        messages = [{"role": "user", "content": "What is 2+2?"}]

        def fake_decide(state, questions, timeout=2.0, use=""):
            calls.append(use)

        async def run():
            logger = pipo_activity.PipoActivity()
            logger.log_pre_api_call("nemotron", messages, kwargs)
            await logger.async_log_pre_api_call("nemotron", messages, kwargs)
            await asyncio.sleep(0.1)

        with (
            patch.object(pipo_activity, "_DIR", Path(self.tmp.name)),
            patch.object(pipo_activity, "_FILE", self.activity_file),
            patch.object(pipo_activity.decide, "decide", side_effect=fake_decide),
        ):
            asyncio.run(run())
        self.assertEqual(calls, ["max-route-shadow"])


if __name__ == "__main__":
    unittest.main()
