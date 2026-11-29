from .admin_menu import router as admin_menu_router
from .create_link import router as create_link_router
from .stats import router as stats_router
from .tracking import router as tracking_router
from .worker_cabinet import router as worker_cabinet_router

__all__ = [
    "admin_menu_router",
    "create_link_router",
    "stats_router",
    "tracking_router",
    "worker_cabinet_router",
]
