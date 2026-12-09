from app.apis.auth import auth_router
from app.apis.events import events_router
from app.apis.webhooks import webhooks_router

API_ROUTERS = [
    (events_router, {"prefix": "/events"}),
    (auth_router, {"prefix": "/auth/google"}),
    (webhooks_router, {"prefix": "/webhooks"}),
]
