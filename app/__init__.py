import os
from flask import Flask, render_template, jsonify, request
from flask_login import current_user
from sqlalchemy import inspect, text
from werkzeug.middleware.proxy_fix import ProxyFix
from config import config_by_name
from app.extensions import db, login_manager, csrf
from app.models import User, Notification
from app.routes import register_blueprints
from app.services.seed_service import seed_demo_data


def create_app(config_name: str | None = None) -> Flask:
    env_name = config_name or os.environ.get("FLASK_ENV", "development")
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_by_name.get(env_name, config_by_name["development"]))
    if not app.config.get("TESTING", False):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @login_manager.unauthorized_handler
    def handle_unauthorized():
        if request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required."}), 401
        from flask import redirect, url_for, flash
        flash("Please sign in to access this page.", "info")
        return redirect(url_for("auth.login", next=request.path))

    register_blueprints(app)

    @app.context_processor
    def inject_global_ui_state():
        unread_count = 0
        if current_user.is_authenticated:
            unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return {
            "unread_notifications_count": unread_count,
            "brand_name": "CALLETON",
            "brand_subtitle": "Intelligent Assistive Mobility & WINS",
        }

    @app.errorhandler(403)
    def forbidden_error(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Forbidden."}), 403
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found_error(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found."}), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def internal_error(error):
        db.session.rollback()
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error."}), 500
        return render_template("errors/500.html"), 500

    with app.app_context():
        db.create_all()
        _ensure_device_bluetooth_columns()
        if not app.config.get("TESTING", False):
            seed_demo_data()

    return app


def _ensure_device_bluetooth_columns() -> None:
    """Safely add Bluetooth columns to existing SQLite/PostgreSQL devices tables if missing."""
    inspector = inspect(db.engine)
    if "devices" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("devices")}
    statements = []
    if "connection_type" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN connection_type VARCHAR(30) NOT NULL DEFAULT 'simulated'")
    if "bluetooth_device_name" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN bluetooth_device_name VARCHAR(120)")
    if "bluetooth_device_id" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN bluetooth_device_id VARCHAR(120)")
    if "bluetooth_connected_at" not in existing:
        dt_type = "TIMESTAMP" if db.engine.dialect.name == "postgresql" else "DATETIME"
        statements.append(f"ALTER TABLE devices ADD COLUMN bluetooth_connected_at {dt_type}")
    if "temperature_c" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN temperature_c FLOAT DEFAULT 35.8")
    if "vibration_level" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN vibration_level FLOAT DEFAULT 0.18")
    if "fault_status" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN fault_status VARCHAR(80) NOT NULL DEFAULT 'Normal'")
    if "charging_status" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN charging_status VARCHAR(40) NOT NULL DEFAULT 'Discharging (In Use)'")
    if "last_sequence_number" not in existing:
        statements.append("ALTER TABLE devices ADD COLUMN last_sequence_number INTEGER NOT NULL DEFAULT 0")
    if "is_active" not in existing:
        bool_default = "TRUE" if db.engine.dialect.name == "postgresql" else "1"
        statements.append(f"ALTER TABLE devices ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT {bool_default}")

    if statements:
        for stmt in statements:
            db.session.execute(text(stmt))
        db.session.commit()

    # Safe upgrades for synthetic data flags and patient metadata
    bool_false = "FALSE" if db.engine.dialect.name == "postgresql" else "0"
    table_cols = {
        "devices": [
            ("device_code", "VARCHAR(40)"),
        ],
        "patients": [
            ("patient_code", "VARCHAR(40)"),
            ("age", "INTEGER"),
            ("gender", "VARCHAR(30)"),
            ("is_synthetic", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
        ],
        "transmission_queue": [
            ("is_synthetic", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
        ],
        "delivery_acknowledgements": [
            ("is_synthetic", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
        ],
        "network_events": [
            ("is_synthetic", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
        ],
    }
    changed = False
    for tbl, cols in table_cols.items():
        if tbl not in inspector.get_table_names():
            continue
        cur = {c["name"] for c in inspector.get_columns(tbl)}
        for col_name, col_type in cols:
            if col_name not in cur:
                db.session.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_type}"))
                changed = True
    if changed:
        db.session.commit()
