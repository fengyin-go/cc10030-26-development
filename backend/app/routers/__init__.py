"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, tariff

# 固定路径的专用接口必须排在动态 /api/{module} 资源路由之前，
# 否则 /api/tariff/overlap 会被当成模块条目 id 匹配。
ROUTERS = [tariff, resource]
