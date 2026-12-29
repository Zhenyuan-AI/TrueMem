#!/usr/bin/env python3
"""O4 四维万物药库处方契约单测 (标准库 unittest, 零五行导入)."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from plugins.prescription_gate.materia_medica import (  # noqa: E402
    InMemoryMateriaMedica, MateriaMedicaError, PrescriptionItem,
    PrescriptionService, RemedyProfile)
from plugins.prescription_gate.permission_gate import (  # noqa: E402
    PermissionGate, PermissionGateError)


def make_service():
    lib = InMemoryMateriaMedica([
        RemedyProfile("remedy-a", efficacy=0.8, risk=0.2,
                      compatibility=frozenset({"oral"}), cost=3.0),
        RemedyProfile("remedy-b", efficacy=0.5, risk=0.1,
                      contraindications=frozenset({"pregnancy"}), cost=1.0),
        RemedyProfile("remedy-c", efficacy=0.9, risk=0.9, cost=9.0),
    ])
    gate = PermissionGate(signing_secret="test-only-secret")
    return PrescriptionService(provider=lib, gate=gate), gate


def make_plan(svc, **kw):
    return svc.compose(tenant_id="tenant-1", action_scope="external_write",
                       items=[PrescriptionItem("remedy-a"),
                              PrescriptionItem("remedy-b", 2.0)], **kw)


class TestCompose(unittest.TestCase):
    def test_four_dimension_totals_and_plan_id_stable(self):
        svc, _ = make_service()
        plan = make_plan(svc, context={"tags": ["adult"]})
        self.assertAlmostEqual(plan.total_efficacy, 0.8 + 1.0)
        self.assertAlmostEqual(plan.total_risk, 0.2 + 0.2)
        self.assertAlmostEqual(plan.total_cost, 3.0 + 2.0)
        self.assertEqual(plan.plan_id, make_plan(
            svc, context={"tags": ["adult"]}).plan_id)

    def test_unknown_duplicate_and_bad_scope_rejected(self):
        svc, _ = make_service()
        with self.assertRaises(MateriaMedicaError):
            svc.compose(tenant_id="t", action_scope="external_write",
                        items=[PrescriptionItem("nope")])
        with self.assertRaises(MateriaMedicaError):
            svc.compose(tenant_id="t", action_scope="external_write",
                        items=[PrescriptionItem("remedy-a")] * 2)
        with self.assertRaises(MateriaMedicaError):
            svc.compose(tenant_id="t", action_scope="read_only",
                        items=[PrescriptionItem("remedy-a")])

    def test_contraindication_and_risk_limit_rejected(self):
        svc, _ = make_service()
        with self.assertRaises(MateriaMedicaError):
            make_plan(svc, context={"tags": ["pregnancy"]})
        with self.assertRaises(MateriaMedicaError):
            svc.compose(tenant_id="t", action_scope="delete_data",
                        items=[PrescriptionItem("remedy-c", 2.0)])

    def test_profile_validation(self):
        with self.assertRaises(MateriaMedicaError):
            RemedyProfile("x", efficacy=2.0, risk=0.0)
        with self.assertRaises(MateriaMedicaError):
            PrescriptionItem("x", dosage=0)


class TestExecuteGate(unittest.TestCase):
    def test_execute_only_after_gate_passes(self):
        svc, gate = make_service()
        plan = make_plan(svc)
        receipt = gate.issue_receipt(
            tenant_id="tenant-1", approved_by="boss",
            action_scope="external_write",
            target_descriptor=plan.target_descriptor)
        calls = []
        result = svc.execute(plan, receipt,
                             lambda p: calls.append(p.plan_id) or "done")
        self.assertEqual(result, "done")
        self.assertEqual(calls, [plan.plan_id])

    def test_missing_receipt_never_executes(self):
        svc, _ = make_service()
        calls = []
        with self.assertRaises(PermissionGateError):
            svc.execute(make_plan(svc), None, lambda p: calls.append(1))
        self.assertEqual(calls, [])

    def test_cross_tenant_and_replay_rejected(self):
        svc, gate = make_service()
        plan = make_plan(svc)
        wrong = gate.issue_receipt(
            tenant_id="other", approved_by="boss",
            action_scope="external_write",
            target_descriptor=plan.target_descriptor)
        with self.assertRaises(PermissionGateError):
            svc.execute(plan, wrong, lambda p: "x")
        ok = gate.issue_receipt(
            tenant_id="tenant-1", approved_by="boss",
            action_scope="external_write",
            target_descriptor=plan.target_descriptor)
        svc.execute(plan, ok, lambda p: "x")
        with self.assertRaises(PermissionGateError):  # nonce 单次防重放
            svc.execute(plan, ok, lambda p: "x")

    def test_tampered_plan_target_rejected(self):
        svc, gate = make_service()
        plan = make_plan(svc)
        receipt = gate.issue_receipt(
            tenant_id="tenant-1", approved_by="boss",
            action_scope="external_write",
            target_descriptor=plan.target_descriptor)
        other = svc.compose(tenant_id="tenant-1",
                            action_scope="external_write",
                            items=[PrescriptionItem("remedy-a")])
        with self.assertRaises(PermissionGateError):
            svc.execute(other, receipt, lambda p: "x")

    def test_no_wuxing_import(self):
        src = (pathlib.Path(__file__).resolve().parents[1]
               / "plugins/prescription_gate/materia_medica.py").read_text()
        imports = [ln for ln in src.splitlines()
                   if ln.startswith(("import ", "from "))]
        self.assertFalse(any("wuxing" in ln for ln in imports), imports)

    def test_reject_nan_inf_bool_dosage_and_profile(self):
        for bad in (float("nan"), float("inf"), float("-inf"), True):
            with self.assertRaises(MateriaMedicaError):
                PrescriptionItem("r1", dosage=bad)
        with self.assertRaises(MateriaMedicaError):
            RemedyProfile(remedy_id="r_nan", efficacy=float("nan"), risk=0.1, cost=1.0)
        with self.assertRaises(MateriaMedicaError):
            RemedyProfile(remedy_id="r_inf", efficacy=0.5, risk=float("inf"), cost=1.0)
        for bad_risk in (float("nan"), float("inf"), -0.1, True):
            with self.assertRaises(MateriaMedicaError):
                PrescriptionService(InMemoryMateriaMedica(), PermissionGate(signing_secret="s"), max_total_risk=bad_risk)


if __name__ == "__main__":
    unittest.main()
