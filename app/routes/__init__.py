from app.routes.auth import auth_bp
from app.routes.dashboard import dashboard_bp
from app.routes.health import health_bp
from app.routes.medicines import medicines_bp
from app.routes.activities import activities_bp
from app.routes.injuries import injuries_bp
from app.routes.appointments import appointments_bp
from app.routes.devices import devices_bp
from app.routes.notifications import notifications_bp
from app.routes.admin import admin_bp
from app.routes.api import api_bp
from app.routes.calleton import calleton_bp
from app.routes.testing import testing_bp
from app.routes.pwa import pwa_bp
from app.routes.access_portal import access_bp


def register_blueprints(app):
    for bp in (
        auth_bp,
        dashboard_bp,
        health_bp,
        medicines_bp,
        activities_bp,
        injuries_bp,
        appointments_bp,
        devices_bp,
        notifications_bp,
        admin_bp,
        api_bp,
        calleton_bp,
        testing_bp,
        pwa_bp,
        access_bp,
    ):
        app.register_blueprint(bp)
