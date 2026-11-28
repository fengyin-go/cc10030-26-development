"""标准库可运行的领域规则验证（不依赖 FastAPI/pytest）。

覆盖：同港重叠费率查询、计费单位一致性、岸单/报账金额核对、
待核合同来源先按现场价结算、证明核实后差额另办且原票保留、旧油单保留原费率。
"""
from __future__ import annotations

import sys
import unittest
from datetime import date

sys.path.insert(0, "/workspace/backend")

from app.services.fuel_tariff import (  # noqa: E402
    CONTRACT_NONE,
    CONTRACT_PENDING,
    CONTRACT_SUBMITTED,
    CONTRACT_VERIFIED,
    find_overlaps,
    parse_iso_date,
    pick_tariff,
    to_number,
)
from app.services.fuel_log import FuelLogService  # noqa: E402
from app.services.tariff import TariffService  # noqa: E402
from app.seed import SEED_ROWS  # noqa: E402
from app.store import store  # noqa: E402


def reset_store() -> None:
    """每个用例前把内存仓库恢复成种子数据，避免用例间相互污染。"""
    store._tables = {  # noqa: SLF001 - 测试里直接重置内存仓库
        name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
    }


class TariffOverlapTests(unittest.TestCase):
    def setUp(self):
        reset_store()
        self.svc = TariffService()

    def test_overlap_on_dec8_returns_ton_rates(self):
        result = self.svc.overlap_query("东港", "2026-12-08")
        self.assertTrue(result["ok"])
        self.assertTrue(result["overlap"])
        self.assertEqual(len(result["items"]), 3)  # 含1张元/桶费率
        per_ton = [row for row in result["items"] if row["计费单位"] == "元/吨"]
        self.assertEqual(sorted(row["id"] for row in per_ton), [4, 5])
        rates = {row["标准费率"] for row in per_ton}
        self.assertEqual(rates, {8, 9})
        sources = {row["适用来源"] for row in per_ton}
        self.assertEqual(sources, {"合同货", "现场采购"})
        # 元/桶费率虽在同港同日生效，但单位不同，油单选凭据时必须排除
        self.assertIn(6, [row["id"] for row in result["items"]])

    def test_query_uses_actual_supply_day_not_field_search(self):
        # 12月8日命中；11月8日（生效前）与次年1月（失效后）都不命中
        self.assertEqual(len(self.svc.overlap_query("东港", "2026-11-08")["items"]), 0)
        self.assertEqual(len(self.svc.overlap_query("东港", "2027-01-08")["items"]), 0)
        # 首尾日都在生效区间内
        self.assertEqual(len(self.svc.overlap_query("东港", "2026-12-01")["items"]), 3)
        self.assertEqual(len(self.svc.overlap_query("东港", "2026-12-31")["items"]), 3)

    def test_other_port_not_matched(self):
        items = find_overlaps("西港", date(2026, 12, 8))
        self.assertEqual([row["id"] for row in items], [7])
        self.assertEqual(self.svc.overlap_query("东港", "bad-date")["ok"], False)
        self.assertEqual(self.svc.overlap_query("", "2026-12-08")["ok"], False)

    def test_only_approved_rates_returned(self):
        for row in find_overlaps("东港", date(2026, 12, 8)):
            self.assertEqual(row["status"], "已审定")


class TariffSelectionTests(unittest.TestCase):
    def test_unit_mismatch_excluded(self):
        # 元/桶 的润滑油费率不能用于按吨的油单
        picked = pick_tariff("东港", date(2026, 12, 8), "元/吨", False)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["计费单位"], "元/吨")
        self.assertIsNone(pick_tariff("东港", date(2026, 12, 8), "元/升", False))

    def test_contract_rate_requires_verified_proof(self):
        pending_pick = pick_tariff("东港", date(2026, 12, 8), "元/吨", False)
        self.assertEqual(pending_pick["标准费率"], 9)  # 待核时只能取现场价
        verified_pick = pick_tariff("东港", date(2026, 12, 8), "元/吨", True)
        self.assertEqual(verified_pick["标准费率"], 8)  # 核实后取合同价

    def test_helpers(self):
        self.assertEqual(parse_iso_date("2026-12-08"), date(2026, 12, 8))
        self.assertIsNone(parse_iso_date("不是日期"))
        self.assertEqual(to_number("18"), 18.0)
        self.assertIsNone(to_number(""))


def _make_fuel_log(svc: FuelLogService, **overrides) -> int:
    values = {
        "船舶编号": "FUEL-T",
        "加油港口": "东港",
        "燃料类型": "船用燃油",
        "计费单位": "元/吨",
        "加油数量": 2,
        "岸单数量": 2,
        "报账金额": 18,
        "加油日期": "2026-12-08",
        "合同来源": CONTRACT_PENDING,
        "经手人员": "测试港代",
    }
    values.update(overrides)
    entry, missing = svc.create_entry(values)
    assert entry is not None, missing
    svc.run_action(entry["id"], "核验燃料")
    return entry["id"]


class FuelSettlementTests(unittest.TestCase):
    def setUp(self):
        reset_store()
        self.svc = FuelLogService()

    def test_pending_contract_settles_at_spot_rate_18(self):
        entry_id = _make_fuel_log(self.svc)
        entry, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNotNone(entry, msg)
        self.assertEqual(entry["status"], "已结算")
        self.assertEqual(entry["适用费率编号"], 5)  # 现场价9元凭据
        self.assertEqual(entry["结算金额"], 18)
        self.assertIn("18", entry["应付结果"])
        self.assertIn("现场价", entry["应付结果"])
        self.assertEqual(entry["合同来源"], CONTRACT_PENDING)  # 证明仍待核

    def test_settlement_requires_verified_status(self):
        entry, _ = self.svc.create_entry({
            "船舶编号": "FUEL-T2", "加油港口": "东港", "燃料类型": "船用燃油",
            "计费单位": "元/吨", "加油数量": 1, "岸单数量": 1, "报账金额": 9,
            "加油日期": "2026-12-08", "合同来源": CONTRACT_NONE,
        })
        result, msg = self.svc.run_action(entry["id"], "提交结算")
        self.assertIsNone(result)
        self.assertIn("核验", msg)

    def test_shore_quantity_mismatch_blocked(self):
        entry_id = _make_fuel_log(self.svc, 岸单数量=1.9)
        result, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNone(result)
        self.assertIn("岸单数量", msg)

    def test_claim_amount_mismatch_blocked(self):
        entry_id = _make_fuel_log(self.svc, 报账金额=16)  # 待核合同不能按8元报
        result, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNone(result)
        self.assertIn("报账金额", msg)

    def test_unit_mismatch_blocks_settlement(self):
        entry_id = _make_fuel_log(self.svc, 计费单位="元/升")
        result, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNone(result)
        self.assertIn("单位", msg)

    def test_settlement_idempotent_and_keeps_rate(self):
        entry_id = _make_fuel_log(self.svc)
        first, _ = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNotNone(first)
        again, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNone(again)
        self.assertIn("保留原费率", msg)

    def test_proof_then_verify_creates_separate_diff_record(self):
        entry_id = _make_fuel_log(self.svc)
        settled, _ = self.svc.run_action(entry_id, "提交结算")
        self.assertEqual(settled["结算金额"], 18)

        # 补交合同证明：暂不改原票
        submitted, msg = self.svc.run_action(entry_id, "补交合同证明", remark="HT-BJ-20261208-01")
        self.assertIsNotNone(submitted, msg)
        self.assertEqual(submitted["合同来源"], CONTRACT_SUBMITTED)
        self.assertEqual(submitted["结算金额"], 18)

        # 未填证明编号应被拒绝
        bad, msg = self.svc.run_action(_make_fuel_log(self.svc), "补交合同证明", remark="  ")
        self.assertIsNone(bad)
        self.assertIn("证明编号", msg)

        # 核实：另办2元差额单，原票保留18元
        verified, msg = self.svc.run_action(entry_id, "核实合同证明")
        self.assertIsNotNone(verified, msg)
        self.assertEqual(verified["合同来源"], CONTRACT_VERIFIED)
        self.assertEqual(verified["结算金额"], 18)  # 原票不直接改成16

        rows = store.rows("fuel_log")
        diffs = [
            r for r in rows
            if str(r.get("备注说明") or "").startswith(f"原结算原号 {entry_id} ")
        ]
        self.assertEqual(len(diffs), 1)
        diff = diffs[0]
        self.assertEqual(diff["结算金额"], 2)
        self.assertEqual(diff["报账金额"], 2)
        self.assertEqual(diff["适用费率编号"], 4)  # 合同价8元凭据
        self.assertEqual(diff["合同证明编号"], "HT-BJ-20261208-01")
        self.assertEqual(diff["status"], "已结算")
        self.assertIn(str(entry_id), diff["应付结果"])

        # 原票仍可按原号查到18元
        original = store.find("fuel_log", entry_id)
        self.assertEqual(original["结算金额"], 18)
        self.assertIn(f"#{diff['id']}", original["应付结果"])

    def test_verify_without_submission_blocked(self):
        entry_id = _make_fuel_log(self.svc)
        result, msg = self.svc.run_action(entry_id, "核实合同证明")
        self.assertIsNone(result)
        self.assertIn("补交合同证明", msg)

    def test_verified_contract_settles_directly_at_16(self):
        entry_id = _make_fuel_log(self.svc, 报账金额=16)
        # 证明先核实（未结算状态），再按合同价提交
        self.svc.run_action(entry_id, "补交合同证明", remark="HT-EARLY-1")
        verified, msg = self.svc.run_action(entry_id, "核实合同证明")
        self.assertIsNotNone(verified, msg)
        entry, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNotNone(entry, msg)
        self.assertEqual(entry["适用费率编号"], 4)
        self.assertEqual(entry["结算金额"], 16)

    def test_seed_old_settled_fuel_keeps_original_rate(self):
        # 已核准旧油单 #5 保留原费率，重提结算会被拒绝
        old = store.find("fuel_log", 5)
        self.assertEqual(old["结算金额"], 45)
        result, msg = self.svc.run_action(5, "提交结算")
        self.assertIsNone(result)
        self.assertIn("已结算", msg)
        self.assertEqual(store.find("fuel_log", 5)["结算金额"], 45)

    def test_non_contract_spot_settlement(self):
        entry_id = _make_fuel_log(self.svc, 合同来源=CONTRACT_NONE)
        entry, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNotNone(entry, msg)
        self.assertEqual(entry["结算金额"], 18)
        self.assertIn("现场价", entry["应付结果"])

    def test_pending_contract_without_spot_rate_blocks_payment(self):
        # 北港只有合同价、没有现场采购价：待核油单在证明核实前不得付款
        tariff_svc = TariffService()
        created, missing = tariff_svc.create_entry({
            "服务项目": "船舶燃油补给费", "适用港口": "北港", "适用来源": "合同货",
            "计费单位": "元/吨", "标准费率": 7, "生效日期": "2026-12-01",
            "失效日期": "2026-12-31",
        })
        self.assertIsNotNone(created, missing)
        tariff_svc.run_action(created["id"], "审定费率")

        entry_id = _make_fuel_log(self.svc, 加油港口="北港", 报账金额=14)
        result, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNone(result)
        self.assertIn("合同补给证明核实后发出", msg)

        # 证明核实后即可按合同价 7 元/吨结算 14 元
        self.svc.run_action(entry_id, "补交合同证明", remark="HT-BG-1")
        verified, msg = self.svc.run_action(entry_id, "核实合同证明")
        self.assertIsNotNone(verified, msg)
        settled, msg = self.svc.run_action(entry_id, "提交结算")
        self.assertIsNotNone(settled, msg)
        self.assertEqual(settled["结算金额"], 14)
        self.assertEqual(settled["适用费率编号"], created["id"])

    def test_no_diff_when_contract_rate_not_lower(self):
        # 核实后合同价不低于已付现场价时，不另办差额单
        tariff_svc = TariffService()
        created, _ = tariff_svc.create_entry({
            "服务项目": "船舶燃油补给费", "适用港口": "南港", "适用来源": "合同货",
            "计费单位": "元/吨", "标准费率": 9, "生效日期": "2026-12-01",
            "失效日期": "2026-12-31",
        })
        tariff_svc.run_action(created["id"], "审定费率")
        spot, _ = tariff_svc.create_entry({
            "服务项目": "船舶燃油补给费", "适用港口": "南港", "适用来源": "现场采购",
            "计费单位": "元/吨", "标准费率": 9, "生效日期": "2026-12-01",
            "失效日期": "2026-12-31",
        })
        tariff_svc.run_action(spot["id"], "审定费率")

        entry_id = _make_fuel_log(self.svc, 加油港口="南港", 报账金额=18)
        self.svc.run_action(entry_id, "提交结算")
        before = len(store.rows("fuel_log"))
        self.svc.run_action(entry_id, "补交合同证明", remark="HT-NG-1")
        verified, msg = self.svc.run_action(entry_id, "核实合同证明")
        self.assertIsNotNone(verified, msg)
        self.assertEqual(len(store.rows("fuel_log")), before)  # 无差额单产生
        self.assertEqual(store.find("fuel_log", entry_id)["结算金额"], 18)


if __name__ == "__main__":
    unittest.main(verbosity=2)
