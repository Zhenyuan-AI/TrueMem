#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6.7.6/v6.7.7 单元测试：单子仓提速、core.contracts.wuxing v1.0.0 冻结卡口、O1 SQLite WAL 与跨视角 grants 一致性。"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_v7_boundaries as cb
import workspace_fs as wfs
from core.contracts.wuxing import (
    BirthInput,
    Certainty,
    DayMaster,
    DoctrineHit,
    DoctrineManifest,
    DoctrineQuery,
    DoctrineRecord,
    EffectiveChart,
    IDoctrineProvider,
    IWuxingEngine,
    NatalChart,
    Pillars,
    PillarSlot,
    Provenance,
    RevisionRequest,
    SoftAdvice,
    TransitState,
    WuxingContractError,
    WuxingDiagnosis,
    WuxingScores,
    YinYangVector,
)
from plugins.storage_tenant.schema import init_ops_db


class TestV676Stage1PerfAndCore(unittest.TestCase):
    def test_summarize_single_workspace_ignores_other_huge_workspaces(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ws = tmp / "workspaces"
            ops = tmp / "ops_memory"
            ops.mkdir(parents=True)
            (ws / "worker-a" / "notes").mkdir(parents=True)
            (ws / "worker-a" / "notes" / "a.md").write_text("hello", encoding="utf-8")
            (ws / "_public" / "huge").mkdir(parents=True)
            for i in range(50):
                (ws / "_public" / "huge" / f"f{i}.txt").write_text("x" * 100, encoding="utf-8")

            info = wfs.summarize_single_workspace(ws, ops, "worker-a")
            self.assertEqual(info["bot"], "worker-a")
            self.assertEqual(info["files"], 1)
            self.assertEqual(info["top_folders"], ["notes"])

    def test_frozen_wuxing_v100_contracts_validation(self) -> None:
        bi = BirthInput(birth_local_iso="2026-12-26T12:00:00")
        bi.validate()
        self.assertEqual(bi.time_zone, "Asia/Shanghai")
        self.assertTrue(bi.tz_assumed)

        prov = Provenance(
            engine_id="o3-ref",
            engine_version="1.0.0",
            algorithm_version="t04-v1.0",
            day_boundary="zi_chu",
            computed_at="2026-12-27T01:00:00+08:00",
            input_hash="in_sha",
            output_hash="out_sha",
        )
        cert = Certainty(level="approx", reasons=["tz_assumed"], tz_assumed=True)
        pillars = Pillars(
            year=PillarSlot("丙午", 42),
            month=PillarSlot("庚子", 36),
            day=PillarSlot("甲子", 0),
            hour=PillarSlot("庚午", 6),
        )
        chart = NatalChart(
            natal_chart_id="nc_001",
            pillars=pillars,
            day_master=DayMaster(stem="甲", element="wood", yin_yang="yang"),
            natal_wuxing_scores=WuxingScores(wood=0.25, fire=0.20, earth=0.20, metal=0.20, water=0.15),
            yin_yang_vector=YinYangVector(polarity=0.2, temperature=-0.1, density=0.0, velocity=0.3),
            congenital_tendency="wood_yang_explorer",
            certainty=cert,
            provenance=prov,
            ten_gods_profile={"zheng_yin": 0.4, "shi_shen": 0.6},
            transcendence_alpha=0.15,
            advisory_only=True,
        )
        chart.validate()

        ts = TransitState(
            at_local_iso="2026-12-26T20:00:00+08:00",
            day_pillar=PillarSlot("甲子", 0),
            flow={"fire": 0.1},
            certainty=cert,
            provenance=prov,
            da_yun="辛丑",
            liu_nian="丙午",
        )
        ts.validate()

        # Hard boundary 1: advisory_only=False must fail closed
        bad_adv = NatalChart(
            natal_chart_id="nc_bad",
            pillars=pillars,
            day_master=DayMaster(stem="甲", element="wood", yin_yang="yang"),
            natal_wuxing_scores=WuxingScores(),
            yin_yang_vector=YinYangVector(),
            congenital_tendency="bad",
            certainty=cert,
            provenance=prov,
            advisory_only=False,
        )
        with self.assertRaises(WuxingContractError):
            bad_adv.validate()

        # Hard boundary 2: index0 out of [0, 59] must fail closed
        with self.assertRaises(WuxingContractError):
            PillarSlot("甲子", 60).validate()

        # Score normalization check
        with self.assertRaises(WuxingContractError):
            WuxingScores(wood=0.5, fire=0.5, earth=0.5, metal=0.0, water=0.0).validate()

        self.assertTrue(hasattr(IWuxingEngine, "compute_natal_chart"))
        self.assertTrue(hasattr(IWuxingEngine, "propose_effective"))
        self.assertTrue(hasattr(IDoctrineProvider, "reload"))
        self.assertTrue(hasattr(IDoctrineProvider, "mode"))

        # Validate the 6 additional O3 v1.0.0 types & fail-closed checks
        rev_req = RevisionRequest(reason="post_behavior_adjustment", proposed_delta={"water": 0.05})
        rev_req.validate()
        eff = EffectiveChart(natal_chart_id="nc_001", revision=1, effective_wuxing_scores={"water": 0.25})
        eff.validate()
        with self.assertRaises(WuxingContractError):
            EffectiveChart(natal_chart_id="nc_001", revision=1, effective_wuxing_scores={"water": 0.25}, advisory_only=False).validate()

        diag = WuxingDiagnosis(labels=["wood_strong"], scores={"wood": 0.35}, certainty=cert)
        diag.validate()
        adv = SoftAdvice(advice_id="adv_1", text="slow down", rank=1, tiers=["harmonize_pivot"], doctrine_refs=["WX-0001"])
        adv.validate()
        with self.assertRaises(WuxingContractError):
            SoftAdvice(advice_id="adv_bad", text="x", rank=1, tiers=["invalid_tier"]).validate()
        with self.assertRaises(WuxingContractError):
            SoftAdvice(advice_id="adv_bad2", text="x", rank=1, tiers=["gentle_disperse"], advisory_only=False).validate()

        drec = DoctrineRecord(
            doctrine_id="WX-0001", source="vol1", text="sample", tags=["wood"],
            weight=0.8, license="inner", version="1.0.0", updated_at="2026-12-27T00:00:00Z",
        )
        drec.validate()
        hit = DoctrineHit(record=drec, score=0.9, matched_rules=["wood"], excerpt="sample")
        self.assertEqual(hit.record.doctrine_id, "WX-0001")
        self.assertEqual(DoctrineManifest("p1", "1.0.0", "abc", 10).schema_version, "1.0.0")
        self.assertEqual(DoctrineQuery(text="wood").top_k, 10)
        with self.assertRaises(WuxingContractError):
            Certainty(level="high").validate()
        # Reject bool as numeric value across contract validators
        with self.assertRaises(WuxingContractError):
            PillarSlot("甲子", True).validate()
        with self.assertRaises(WuxingContractError):
            WuxingScores(wood=True, fire=0.0, earth=0.0, metal=0.0, water=0.0).validate()
        with self.assertRaises(WuxingContractError):
            EffectiveChart(natal_chart_id="nc_001", revision=True, effective_wuxing_scores={"water": 0.25}).validate()
        with self.assertRaises(WuxingContractError):
            RevisionRequest(reason="bool_test", proposed_delta={"water": True}).validate()
        with self.assertRaises(WuxingContractError):
            BirthInput(birth_local_iso="2026-12-26T12:00:00", longitude=True).validate()

    def test_o1_sqlite_wal_schema_and_append_only_usage_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "truemem_ops.db"
            con = init_ops_db(dbp)
            try:
                mode = con.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(mode).lower(), "wal")
                con.execute(
                    "INSERT INTO usage_ledger(tenant_id, agent, day_str, tool_name, duration_ms, tokens_est, recorded_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("t0", "worker-a", "2026-12-26", "archive_get_my_work", 12.5, 100, "2026-12-26T20:00:00+08:00"),
                )
                con.commit()
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("UPDATE usage_ledger SET duration_ms = 0 WHERE id = 1")
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("DELETE FROM usage_ledger WHERE id = 1")
            finally:
                con.close()

    def test_cross_view_workspace_grants_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ws = tmp / "workspaces"
            ops = tmp / "ops_memory"
            ops.mkdir(parents=True)
            (ws / "worker-a" / "demo").mkdir(parents=True)
            (ws / "worker-a" / "demo" / "x.md").write_text("hi", encoding="utf-8")
            (ws / "worker-b").mkdir(parents=True)
            meta = {
                "worker-a": {"tier": "coordinator", "connected_bots": ["*"]},
                "worker-b": {"tier": "executor", "connected_bots": ["*"]},
            }
            (ops / "member_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            g_rec = wfs.save_folder_grant(ops, owner="worker-a", folder="demo", grantee="worker-b", mode="read")

            self_view = wfs.list_workspace(ws, ops, viewer="worker-b", target_bot="worker-b")
            cross_view = wfs.list_workspace(ws, ops, viewer="worker-b", target_bot="worker-a", folder="demo")
            self_pol = next(g for g in self_view["grants"] if g.get("id") == "POLICY-GLOBAL-PUBLIC-READ")
            cross_pol = next(g for g in cross_view["grants"] if g.get("id") == "POLICY-GLOBAL-PUBLIC-READ")
            self.assertEqual(self_pol["folder"], cross_pol["folder"])
            self.assertEqual(self_pol["exclude"], cross_pol["exclude"])
            self.assertEqual(self_pol["source"], cross_pol["source"])
            cross_ids = {g.get("id") for g in cross_view["grants"]}
            self.assertIn(g_rec["id"], cross_ids)

            # _public board policy preserves POLICY-PUBLIC-BOARD-READ and reports private exclusions accurately
            (ws / "_public" / "docs").mkdir(parents=True)
            (ws / "_public" / "docs" / "a.md").write_text("pub", encoding="utf-8")
            pub_view = wfs.list_workspace(ws, ops, viewer="worker-b", target_bot="_public")
            pub_pol = next(g for g in pub_view["grants"] if g.get("id") == "POLICY-PUBLIC-BOARD-READ")
            self.assertEqual(pub_pol["source"], "public_board")
            self.assertEqual(pub_pol["exclude"], ["private_only", "_private"])
            ok_priv, _ = wfs.check_folder_access(ops, actor="worker-b", owner="_public", rel_path="private_only/secret.txt", need_write=False)
            self.assertFalse(ok_priv)

    def test_v7_boundaries_remain_clean(self) -> None:
        self.assertEqual(cb.check_boundaries(ROOT), [])


if __name__ == "__main__":
    unittest.main()
