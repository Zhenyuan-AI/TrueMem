#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for apps/gateway/colab_dream_runner.py and dream_llm_chat dispatch."""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from apps.gateway.colab_dream_runner import (
    ollama_chat_completion,
    parse_vram_gb,
    recommend_dream_model,
    run_dream_llm_task,
)
from apps.gateway.colab_worker import execute_gpu_task


class TestColabDreamRunner(unittest.TestCase):
    def test_vram_parsing_and_model_selection(self) -> None:
        l4_gpu = {"available": True, "gpus": ["NVIDIA L4, 23034 MiB, 0 %"]}
        a100_gpu = {"available": True, "gpus": ["NVIDIA A100-SXM4-40GB, 40960 MiB, 1 %"]}
        t4_gpu = {"available": True, "gpus": ["Tesla T4, 15360 MiB, 0 %"]}
        cpu_only = {"available": False, "gpus": []}

        self.assertAlmostEqual(parse_vram_gb(l4_gpu), 22.49, places=1)
        self.assertEqual(recommend_dream_model(l4_gpu), "qwen2.5:14b")
        self.assertEqual(recommend_dream_model(a100_gpu), "qwen2.5:32b")
        self.assertEqual(recommend_dream_model(t4_gpu), "qwen2.5:7b")
        self.assertEqual(recommend_dream_model(cpu_only), "qwen2.5:3b")

    @patch("apps.gateway.colab_dream_runner.urllib.request.urlopen")
    def test_ollama_chat_completion_and_worker_dispatch(self, mock_urlopen: MagicMock) -> None:
        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps(
            {
                "model": "qwen2.5:14b",
                "choices": [{"message": {"role": "assistant", "content": "dream distilled ok"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            }
        ).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        mock_urlopen.return_value = fake_resp

        res = ollama_chat_completion([{"role": "user", "content": "hello"}], model="qwen2.5:14b")
        self.assertTrue(res["ok"])
        self.assertEqual(res["content"], "dream distilled ok")

        with patch(
            "apps.gateway.colab_worker.detect_gpu_info",
            return_value={"available": True, "gpus": ["NVIDIA L4, 23034 MiB, 0 %"]},
        ):
            status, out = execute_gpu_task(
                {"payload": {"kind": "dream_llm_chat", "prompt": "distill today's sessions"}}
            )
            self.assertEqual(status, "done")
            self.assertEqual(out["model"], "qwen2.5:14b")
            self.assertEqual(out["content"], "dream distilled ok")

    def test_empty_prompt_rejected(self) -> None:
        status, out = run_dream_llm_task({}, {"available": False, "gpus": []})
        self.assertEqual(status, "failed")
        self.assertIn("requires non-empty", out["error"])

    def test_dream_pulse_helpers_and_dry_run(self) -> None:
        import tempfile
        from pathlib import Path
        from apps.gateway.colab_dream_pulse import (
            END_MARK,
            START_MARK,
            extract_dream_output,
            render_remote_dream_script,
            run_dream_pulse,
        )

        src = render_remote_dream_script("Snapshot Test", model="qwen2.5:14b")
        self.assertIn("qwen2.5:14b", src)
        self.assertEqual(extract_dream_output(f"noise\n{START_MARK}\nhello dream\n{END_MARK}\ntail"), "hello dream")
        with tempfile.TemporaryDirectory() as td:
            res = run_dream_pulse(ops_dir=Path(td), dry_run=True, publish_bus=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])


if __name__ == "__main__":
    unittest.main()
