"""费率核算领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

在通用字段搜索之外，提供按实际补给日检索同港（含重叠）已审定费率的入口，
供港口代理在确认油单结算前取得适用费率凭据。
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Any

from app.services.base import BaseModuleService
from app.services.fuel_tariff import find_overlaps, parse_iso_date


class TariffService(BaseModuleService):
    MODULE = "tariff"
    ENTITY = "费率单"
    OPERATION_TERM = "审定费率"
    LIST_FIELDS = [
        "服务项目", "适用港口", "适用来源", "计费单位", "标准费率", "优惠费率",
        "适用航线", "生效日期", "失效日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["服务项目", "适用港口", "计费单位", "标准费率", "生效日期", "失效日期"]
    STATUS_ORDER = ["草稿", "待审定", "已审定", "已作废"]
    ACTION_RULES = {"审定费率": "已审定", "退回修订": "草稿", "作废费率": "已作废"}
    NEGATIVE_ACTIONS = ["作废费率"]

    def overlap_query(self, port: str, supply_day: str) -> dict[str, Any]:
        """按实际补给日检索同港重叠费率凭据。

        只返回已审定且在补给日处于生效区间内的费率；重叠指同一港口在
        同一天有两张及以上同时生效、但适用来源/费率不同的费率单。
        """
        port = (port or "").strip()
        day = parse_iso_date(supply_day)
        if not port:
            return {
                "ok": False, "message": "请提供加油港口后再查询同港费率",
                "port": port, "supply_day": supply_day, "overlap": False,
                "items": [], "groups": [],
            }
        if day is None or not isinstance(day, date_type):
            return {
                "ok": False, "message": "实际补给日需为 YYYY-MM-DD 格式",
                "port": port, "supply_day": supply_day, "overlap": False,
                "items": [], "groups": [],
            }
        items = find_overlaps(port, day)
        groups = [[int(row.get("id", 0)) for row in items]] if len(items) > 1 else []
        if not items:
            message = f"{port}在{supply_day}没有已审定且生效的费率凭据"
        elif len(items) == 1:
            message = f"{port}在{supply_day}仅有1张生效费率，不存在同港重叠"
        else:
            message = f"{port}在{supply_day}有{len(items)}张同时生效的费率，请按合同证明状态选用"
        return {
            "ok": True,
            "message": message,
            "port": port,
            "supply_day": supply_day,
            "overlap": len(items) > 1,
            "items": items,
            "groups": groups,
        }
