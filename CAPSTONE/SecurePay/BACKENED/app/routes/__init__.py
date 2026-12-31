from app.routes.admin import admin_bp
from app.routes.auth import auth_bp
from app.routes.customer import customer_bp
from app.routes.health import health_bp
from app.routes.merchant import merchant_bp
from app.routes.notifications import notifications_bp

__all__ = [
    "admin_bp",
    "auth_bp",
    "customer_bp",
    "health_bp",
    "merchant_bp",
    "notifications_bp",
]
