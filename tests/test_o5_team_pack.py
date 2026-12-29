import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from plugins.org_proactive.team_pack import (  # noqa: E402
    export_team_pack, import_team_pack, verify_team_pack)

TEAM = {
    "departments": [{"name": "O5", "role": "org ecology",
                     "responsibilities": ["pipeline"],
                     "private_notes": "do not ship"}],
    "playbooks": [{"name": "peer_verified", "title": "peer review",
                   "dispatch": "assigned", "resolution": "peer_review"}],
    "bots": [{"name": "bot-a", "role": "validator", "department": "O5",
              "capabilities": ["code_audit"],
              "innate": {"element": "metal", "api_key": "sk-live-123"},
              "acquired": {"merit_score": 42, "home_path": "/home/x/y"},
              "email": "someone@example.com",
              "persona_summary": "mail me at a@b.com from /home/user/secret"}],
    "charter": {"version": 9,
                "norms": [{"title": "review", "rule": "peer review first"}],
                "circles": []},
}


class TeamPackTest(unittest.TestCase):
    def test_export_sanitizes(self):
        blob = str(export_team_pack(TEAM))
        for leaked in ("sk-live-123", "someone@example.com", "/home/x/y",
                       "/home/user/secret", "do not ship", "a@b.com"):
            self.assertNotIn(leaked, blob)

    def test_verify_and_tamper(self):
        pack = export_team_pack(TEAM)
        self.assertTrue(verify_team_pack(pack))
        bad = copy.deepcopy(pack)
        bad["payload"]["bots"][0]["role"] = "tampered"
        self.assertFalse(verify_team_pack(bad))
        with self.assertRaises(ValueError):
            import_team_pack(bad)

    def test_dry_run_preview_no_apply(self):
        pack = export_team_pack(TEAM)
        out = import_team_pack(pack, existing={}, dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertFalse(out["applied"])
        self.assertEqual(out["preview"]["bots"]["added"], ["bot-a"])
        self.assertEqual(out["ecology"]["bots"], [])

    def test_import_idempotent_and_roundtrip(self):
        pack = export_team_pack(TEAM)
        once = import_team_pack(pack)["ecology"]
        twice = import_team_pack(pack, existing=once)
        self.assertEqual(twice["ecology"], once)
        self.assertEqual(twice["preview"]["bots"]["unchanged"], ["bot-a"])
        self.assertEqual(export_team_pack(once)["checksum_sha256"],
                         pack["checksum_sha256"])

    def test_manifest_counts(self):
        pack = export_team_pack(TEAM)
        self.assertEqual(pack["manifest"],
                         {"departments": 1, "playbooks": 1, "bots": 1,
                          "charter_version": 9, "charter_norms": 1})


if __name__ == "__main__":
    unittest.main()
