#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for apps/gateway/colab_worker.py."""

from __future__ import annotations

import unittest

from apps.gateway.colab_worker import DEFAULT_CAPABILITIES, detect_gpu_info, execute_gpu_task


class TestColabWorker(unittest.TestCase):
    def test_probe_task(self) -> None:
        status, res = execute_gpu_task({"payload": {"kind": "probe"}})
        self.assertEqual(status, "done")
        self.assertEqual(res["capabilities"], DEFAULT_CAPABILITIES)
        self.assertIn("gpu", res)
        self.assertIn("available", detect_gpu_info())

    def test_memory_embed_task(self) -> None:
        status, res = execute_gpu_task({
            "payload": {"kind": "memory_embed", "texts": ["alpha", "beta"], "dim": 16}
        })
        self.assertEqual(status, "done")
        self.assertEqual(res["count"], 2)
        self.assertEqual(res["dim"], 16)
        self.assertEqual(len(res["vectors"][0]), 16)

    def test_dream_batch_and_invalid_kind(self) -> None:
        status, res = execute_gpu_task({
            "payload": {"kind": "dream_batch", "notes": ["note 1", "note 2"]}
        })
        self.assertEqual(status, "done")
        self.assertEqual(res["processed_notes"], 2)

        st2, res2 = execute_gpu_task({"payload": {"kind": "unknown_op"}})
        self.assertEqual(st2, "failed")
        self.assertIn("unsupported", res2["error"])

        st3, _ = execute_gpu_task({"payload": {"kind": "heavy_test", "target": "../outside"}})
        self.assertEqual(st3, "failed")


if __name__ == "__main__":
    unittest.main()
