"""燃料记录领域服务：油单结算必须凭适用费率凭据办理。

结算规则（与费率核算模块联动，规则细节见 fuel_tariff.py）：
- 付款请求必须关联同港、实际补给日生效、计费单位一致的已审定费率凭据；
- 核对岸单数量与油单数量一致、实际报账金额与「数量×费率」一致；
- 合同价只能用于合同补给证明已核实的油单；待核合同来源的油单先按
  现场采购价提交结算，港代凭应付结果决定能否先行付款；
- 证明迟到并核实后，差额在燃料记录中另办一张差额单，原结算原号、
  原金额保留可查，不直接改写原票。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.fuel_tariff import (
    CONTRACT_NONE,
    CONTRACT_PENDING,
    CONTRACT_SUBMITTED,
    CONTRACT_VERIFIED,
    SOURCE_CONTRACT,
    parse_iso_date,
    pick_tariff,
    to_number,
)

AMOUNT_TOLERANCE = 0.01


class FuelLogService(BaseModuleService):
    MODULE = "fuel_log"
    ENTITY = "燃料记录"
    OPERATION_TERM = "核验燃料"
    LIST_FIELDS = [
        "船舶编号", "加油港口", "燃料类型", "计费单位", "加油数量", "岸单数量",
        "报账金额", "单价", "加油日期", "合同来源", "合同证明编号", "适用费率编号",
        "结算金额", "应付结果", "经手人员", "备注说明",
    ]
    REQUIRED_FIELDS = ["船舶编号", "加油港口", "燃料类型"]
    STATUS_ORDER = ["草稿", "待核验", "已核验", "已结算"]
    ACTION_RULES = {"核验燃料": "已核验", "退回修正": "草稿", "提交结算": "已结算"}
    NEGATIVE_ACTIONS = []

    PROOF_PENDING = (CONTRACT_PENDING, CONTRACT_SUBMITTED)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        # 新油单默认按非合同货处理；港代勾选待核合同来源后再进入凭据流程
        entry.setdefault("合同来源", CONTRACT_NONE)
        if not entry.get("合同来源"):
            entry["合同来源"] = CONTRACT_NONE
        entry.setdefault("应付结果", "")
        entry.setdefault("适用费率编号", "")
        entry.setdefault("结算金额", "")
        return entry, []

    # ------------------------------------------------------------------
    # 动作分派：结算与合同证明走领域规则，其余动作沿用基类状态流转
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action == "提交结算":
            return self._submit_settlement(entry_id)
        if action == "补交合同证明":
            return self._submit_contract_proof(entry_id, remark)
        if action == "核实合同证明":
            return self._verify_contract_proof(entry_id)
        return super().run_action(entry_id, action)

    # ------------------------------------------------------------------
    # 提交结算：关联费率凭据 + 岸单数量/报账金额核对
    # ------------------------------------------------------------------
    def _submit_settlement(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = self._find(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "已结算":
            return None, f"油单 {entry_id} 已结算并保留原费率，不能重复提交；差额请另办差额单"
        if entry.get("status") != "已核验":
            return None, f"油单 {entry_id} 当前状态为「{entry.get('status')}」，须先核验燃料再提交结算"

        port = str(entry.get("加油港口", "")).strip()
        unit = str(entry.get("计费单位", "")).strip()
        supply_day = parse_iso_date(entry.get("加油日期"))
        qty = to_number(entry.get("加油数量"))
        shore_qty = to_number(entry.get("岸单数量"))
        claim_amount = to_number(entry.get("报账金额"))

        if not port or not unit or supply_day is None:
            return None, "结算资料不全：加油港口、计费单位、加油日期（YYYY-MM-DD）均为必填"
        if qty is None or qty <= 0:
            return None, "加油数量须为正数，无法办理结算"
        if shore_qty is None or shore_qty <= 0:
            return None, "岸单数量须为正数，无法核对岸单"
        if claim_amount is None or claim_amount < 0:
            return None, "实际报账金额须为非负数，无法核对报账"

        # 核对岸单数量：岸单与油单数量不一致不允许付款
        if abs(shore_qty - qty) > AMOUNT_TOLERANCE:
            return None, (
                f"岸单数量 {shore_qty:g} 与油单加油数量 {qty:g} 不一致，"
                "请先修正岸单再提交结算"
            )

        contract_verified = entry.get("合同来源") == CONTRACT_VERIFIED
        tariff = pick_tariff(port, supply_day, unit, contract_verified)
        if tariff is None:
            if entry.get("合同来源") in self.PROOF_PENDING:
                return None, (
                    "该油单合同来源尚待核实，且同港同日没有计费单位一致的现场采购费率；"
                    "付款只能在合同补给证明核实后发出"
                )
            return None, (
                f"{port}在{entry.get('加油日期')}没有计费单位为「{unit}」的生效费率凭据，"
                "不能拿单位不同的费率计算本油单"
            )

        rate = to_number(tariff.get("标准费率"))
        if rate is None:
            return None, f"费率凭据 {tariff.get('id')} 的标准费率无法识别，不能办理结算"
        expected = round(qty * rate, 2)

        # 核对实际报账金额：必须与数量×适用费率一致
        if abs(claim_amount - expected) > AMOUNT_TOLERANCE:
            return None, (
                f"报账金额 {claim_amount:g} 元与凭据核算金额 {expected:g} 元"
                f"（{qty:g} {unit.replace('元/', '')} × {rate:g} 元）不符，请核对后重新提交"
            )

        source = str(tariff.get("适用来源", "")).strip()
        entry["适用费率编号"] = tariff.get("id")
        entry["单价"] = rate
        entry["结算金额"] = expected
        entry["status"] = "已结算"
        entry["pending"] = False
        entry["abnormal"] = False
        if contract_verified or source == SOURCE_CONTRACT:
            entry["应付结果"] = f"油费申请 FEE-{entry_id}：可按合同价付款 {expected:g} 元（凭据#{tariff.get('id')}）"
            message = f"油单 {entry_id} 已关联合同费率凭据#{tariff.get('id')}，可付款 {expected:g} 元"
        else:
            entry["应付结果"] = (
                f"油费申请 FEE-{entry_id}：可先按现场价付款 {expected:g} 元（凭据#{tariff.get('id')}）；"
                "合同来源待核，合同价差额待合同补给证明核实后另办"
            )
            message = (
                f"油单 {entry_id} 已按现场价提交结算 {expected:g} 元，港代可凭应付结果先行付款；"
                "合同证明核实后差额另办，原票不直接改写"
            )
        return entry, message

    # ------------------------------------------------------------------
    # 补交合同证明：登记证明编号，暂不改费率、不改结算结果
    # ------------------------------------------------------------------
    def _submit_contract_proof(self, entry_id: int, remark: str | None) -> tuple[dict[str, Any] | None, str]:
        entry = self._find(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("合同来源") != CONTRACT_PENDING:
            return None, (
                f"油单 {entry_id} 合同来源为「{entry.get('合同来源')}」，"
                f"仅「{CONTRACT_PENDING}」油单可补交合同证明"
            )
        proof_no = (remark or "").strip()
        if not proof_no:
            return None, "补交合同证明须填写合同补给证明编号"
        entry["合同来源"] = CONTRACT_SUBMITTED
        entry["合同证明编号"] = proof_no
        return entry, f"油单 {entry_id} 已登记合同证明 {proof_no}，等待核实；原结算结果暂不变更"

    # ------------------------------------------------------------------
    # 核实合同证明：合同价仅在此时生效；已按现场价结算的，差额另办
    # ------------------------------------------------------------------
    def _verify_contract_proof(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = self._find(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("合同来源") != CONTRACT_SUBMITTED:
            return None, (
                f"油单 {entry_id} 合同来源为「{entry.get('合同来源')}」，"
                f"须先补交合同证明（状态为「{CONTRACT_SUBMITTED}」）才能核实"
            )

        port = str(entry.get("加油港口", "")).strip()
        unit = str(entry.get("计费单位", "")).strip()
        supply_day = parse_iso_date(entry.get("加油日期"))
        qty = to_number(entry.get("加油数量"))
        if supply_day is None or qty is None or not port or not unit:
            return None, "油单港口、计费单位或加油日期缺失，无法按合同价重新核算"

        contract_tariff = pick_tariff(port, supply_day, unit, contract_verified=True)
        if contract_tariff is None or str(contract_tariff.get("适用来源", "")).strip() != SOURCE_CONTRACT:
            return None, (
                f"{port}在{entry.get('加油日期')}没有计费单位为「{unit}」的合同货费率凭据，"
                "合同价不能启用，请退回确认合同证明"
            )

        proof_no = entry.get("合同证明编号", "")
        entry["合同来源"] = CONTRACT_VERIFIED
        contract_rate = to_number(contract_tariff.get("标准费率"))
        contract_amount = round(qty * contract_rate, 2)

        # 尚未结算的油单：核实后下一次提交结算直接走合同价
        if entry.get("status") != "已结算":
            return entry, (
                f"油单 {entry_id} 合同证明已核实，提交结算时将按合同价 {contract_amount:g} 元"
                f"（凭据#{contract_tariff.get('id')}）办理"
            )

        original_amount = to_number(entry.get("结算金额")) or 0.0
        diff = round(original_amount - contract_amount, 2)
        if diff <= AMOUNT_TOLERANCE:
            return entry, f"油单 {entry_id} 合同证明已核实，原结算金额 {original_amount:g} 元不高于合同价，无需补差"

        # 差额另办：新建差额燃料记录，原结算原号与原金额保持不变
        rows = self._rows()
        adjustment = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "status": "已结算",
            "pending": False,
            "abnormal": False,
            "船舶编号": entry.get("船舶编号"),
            "加油港口": port,
            "燃料类型": entry.get("燃料类型"),
            "计费单位": unit,
            "加油数量": qty,
            "岸单数量": to_number(entry.get("岸单数量")) or qty,
            "报账金额": diff,
            "单价": contract_rate,
            "加油日期": entry.get("加油日期"),
            "合同来源": CONTRACT_VERIFIED,
            "合同证明编号": proof_no,
            "适用费率编号": contract_tariff.get("id"),
            "结算金额": diff,
            "应付结果": (
                f"差额补付 {diff:g} 元：原票 #{entry_id} 已按现场价结算 {original_amount:g} 元，"
                f"合同价 {contract_amount:g} 元（凭据#{contract_tariff.get('id')}），沿原票核对差额"
            ),
            "经手人员": entry.get("经手人员"),
            "备注说明": (
                f"原结算原号 {entry_id} 的合同证明 {proof_no} 核实后另办的差额单；"
                f"原票 {original_amount:g} 元保持不变，不直接改为 {contract_amount:g} 元"
            ),
        }
        rows.append(adjustment)
        entry["应付结果"] = (
            f"{entry.get('应付结果', '')}；合同证明 {proof_no} 已核实，差额 {diff:g} 元另办为"
            f"燃料记录 #{adjustment['id']}，本票原结算 {original_amount:g} 元保留可查"
        ).strip("；")
        return entry, (
            f"油单 {entry_id} 合同证明已核实：原结算 {original_amount:g} 元保留，"
            f"差额 {diff:g} 元已另办燃料记录 #{adjustment['id']}（合同价 {contract_amount:g} 元）"
        )

    # ------------------------------------------------------------------
    def _find(self, entry_id: int) -> dict[str, Any] | None:
        from app.store import store

        return store.find(self.MODULE, entry_id)

    def _rows(self) -> list[dict[str, Any]]:
        from app.store import store

        return store.rows(self.MODULE)
