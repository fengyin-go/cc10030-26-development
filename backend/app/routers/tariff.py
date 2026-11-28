"""费率核算专用接口：按实际补给日检索同港重叠费率凭据。

通用字段搜索仍走资源路由；该入口按「加油港口 + 实际补给日」返回
当天同时生效的已审定费率，供港代确认油单结算前取得适用费率凭据。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from app.services.tariff import TariffService

router = APIRouter(prefix="/api/tariff", tags=["费率核算"])


@router.get("/overlap")
def query_overlap(
    port: str = Query(..., description="加油港口，如 东港"),
    supply_day: str = Query(..., description="实际补给日 YYYY-MM-DD"),
) -> dict:
    service = TariffService()
    return service.overlap_query(port=port, supply_day=supply_day)
