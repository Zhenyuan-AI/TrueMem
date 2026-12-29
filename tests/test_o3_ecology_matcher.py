#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O3 可插拔相生接力 / 相克审校撮合与后天履约演化单测。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.wuxing_diagnosis.engine.ecology_matcher import (
    compute_acquired_evolution,
    recommend_handoff_peers,
    recommend_review_peers,
)


class TestO3EcologyMatcher(unittest.TestCase):
    def test_01_generating_handoff_and_overcoming_review(self) -> None:
        author = {"bot": "bot-wood", "dominant_element": "wood", "live_scores": {"wood": 0.4, "fire": 0.15, "earth": 0.15, "metal": 0.15, "water": 0.15}}
        peers = [
            author,
            {"bot": "bot-fire", "dominant_element": "fire", "live_scores": {"wood": 0.15, "fire": 0.4, "earth": 0.15, "metal": 0.15, "water": 0.15}},
            {"bot": "bot-metal", "dominant_element": "metal", "live_scores": {"wood": 0.15, "fire": 0.15, "earth": 0.15, "metal": 0.4, "water": 0.15}},
            {"bot": "bot-water", "dominant_element": "water", "live_scores": {"wood": 0.15, "fire": 0.15, "earth": 0.15, "metal": 0.15, "water": 0.4}},
        ]
        # Wood generates Fire -> bot-fire must rank #1 for handoff, never self
        handoffs = recommend_handoff_peers(author, peers)
        self.assertEqual(handoffs[0]["bot"], "bot-fire")
        self.assertNotIn("bot-wood", [h["bot"] for h in handoffs])

        # Metal overcomes Wood -> bot-metal must rank #1 for red-team review
        reviewers = recommend_review_peers(author, peers)
        self.assertEqual(reviewers[0]["bot"], "bot-metal")
        self.assertTrue(reviewers[0]["advisory_only"])

    def test_02_acquired_evolution_normalized_and_driven_by_metrics(self) -> None:
        natal = {"wood": 0.2, "fire": 0.2, "earth": 0.2, "metal": 0.2, "water": 0.2}
        evo = compute_acquired_evolution(natal, {"done_count": 2, "bugs_caught": 5, "proposals_adopted": 0, "rework_count": 0}, alpha=0.3)
        eff = evo["effective_scores"]
        self.assertAlmostEqual(sum(eff.values()), 1.0, places=5)
        self.assertEqual(evo["dominant_effective"], "metal")
        self.assertGreater(eff["metal"], natal["metal"])
        self.assertTrue(evo["advisory_only"])


if __name__ == "__main__":
    unittest.main()
