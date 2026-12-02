"""业务路由汇总：场景调度路由先于通用资源路由注册，避免动态路径吞掉专用接口。"""
from app.routers import reopening, resource

ROUTERS = [reopening, resource]
