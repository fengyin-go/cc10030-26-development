"""费率凭据与燃料结算的跨模块规则。

费率核算（tariff）与燃料记录（fuel_log）之间的凭据选择规则集中在这里：
- 按实际补给日检索同港已审定费率（含同港重叠费率）；
- 合同价只能用于有合同补给证明的油单，证明未核实前只能用现场采购价；
- 计费单位不同的费率不能用于同一张油单。
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Any

from app.store import store

# 费率「适用来源」取值
SOURCE_CONTRACT = "合同货"
SOURCE_SPOT = "现场采购"
SOURCE_ANY = "合同货/现场采购"

# 油单「合同来源」取值
CONTRACT_NONE = "非合同货"
CONTRACT_PENDING = "待核合同来源"
CONTRACT_SUBMITTED = "已提交待核实"
CONTRACT_VERIFIED = "已核实合同来源"


def parse_iso_date(value: Any) -> date_type | None:
    """解析 ISO 日期字符串，无法解析时返回 None（视为不限日期）。"""
    if value is None:
        return None
    try:
        return date_type.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def tariff_effective_on(row: dict[str, Any], supply_day: date_type) -> bool:
    """费率在补给日当天处于生效区间内（含首尾日），缺失边界视为开放区间。"""
    start = parse_iso_date(row.get("生效日期"))
    end = parse_iso_date(row.get("失效日期"))
    if start is not None and supply_day < start:
        return False
    if end is not None and supply_day > end:
        return False
    return True


def port_match(row: dict[str, Any], port: str) -> bool:
    """费率适用港口与加油港口一致（精确匹配，空值不参与匹配）。"""
    return bool(port) and str(row.get("适用港口", "")).strip() == port.strip()


def to_number(value: Any) -> float | None:
    """把表单里的字符串/数字安全转成数值，失败返回 None。"""
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(value)
    except (ValueError, TypeError):
        return None


def eligible_tariffs(port: str, supply_day: date_type) -> list[dict[str, Any]]:
    """同港、在补给日生效且已审定的全部费率凭据（含重叠费率）。"""
    return [
        row for row in store.rows("tariff")
        if row.get("status") == "已审定"
        and port_match(row, port)
        and tariff_effective_on(row, supply_day)
    ]


def find_overlaps(port: str, supply_day: date_type) -> list[dict[str, Any]]:
    """同港重叠费率查询：返回补给日当天同时有效的已审定费率，按 id 稳定排序。"""
    return sorted(eligible_tariffs(port, supply_day), key=lambda row: int(row.get("id", 0)))


def unit_compatible(tariff_row: dict[str, Any], fuel_unit: str) -> bool:
    """计费单位必须与油单一致，单位不同的费率不能计算同一张油单。"""
    return bool(fuel_unit) and str(tariff_row.get("计费单位", "")).strip() == str(fuel_unit).strip()


def source_allows(tariff_row: dict[str, Any], contract_verified: bool) -> bool:
    """费率适用来源与油单合同状态是否相容。

    合同价（仅合同货）只能用于合同补给证明已核实的油单；
    现场采购价不依赖合同证明，任何油单都可凭以先行付款。
    """
    source = str(tariff_row.get("适用来源", "")).strip()
    if source == SOURCE_CONTRACT:
        return contract_verified
    if source == SOURCE_SPOT:
        return True
    if source == SOURCE_ANY:
        return True
    # 未标注来源的历史费率按现场价处理，保证旧数据仍可办理
    return True


def pick_tariff(
    port: str,
    supply_day: date_type,
    fuel_unit: str,
    contract_verified: bool,
) -> dict[str, Any] | None:
    """按补给日、港口、单位与合同证明状态挑选当前可用费率凭据。"""
    candidates = [
        row for row in eligible_tariffs(port, supply_day)
        if unit_compatible(row, fuel_unit) and source_allows(row, contract_verified)
    ]
    if not candidates:
        return None
    # 同一油单只取一张凭据：已核实合同优先取合同价，否则取现场价
    prefer_contract = contract_verified
    for row in candidates:
        source = str(row.get("适用来源", "")).strip()
        if prefer_contract and source in (SOURCE_CONTRACT, SOURCE_ANY):
            return row
    for row in candidates:
        source = str(row.get("适用来源", "")).strip()
        if not prefer_contract and source in (SOURCE_SPOT, SOURCE_ANY, ""):
            return row
    return candidates[0]
