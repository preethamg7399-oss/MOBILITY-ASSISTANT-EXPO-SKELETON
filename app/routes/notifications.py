from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Notification
from app.services.auth_service import resolve_active_patient, get_accessible_patients

notifications_bp = Blueprint("notifications", __name__)


@notifications_bp.route("/notifications", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if request.method == "POST":
        action = request.form.get("action")
        if action == "mark_read":
            notif_id = request.form.get("notification_id", type=int)
            notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first()
            if notif:
                notif.is_read = True
                db.session.commit()
        elif action == "mark_all_read":
            Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
            db.session.commit()
            flash("All notifications marked as read.", "info")
        elif action == "update_thresholds" and patient:
            updates = {}
            for key in patient.get_thresholds():
                val = request.form.get(key)
                if val is not None and val != "":
                    try:
                        updates[key] = float(val)
                    except ValueError:
                        pass
            patient.set_thresholds(updates)
            db.session.commit()
            flash("Alert thresholds updated. Consult a healthcare professional before altering clinical limits.", "success")
        return redirect(url_for("notifications.index"))

    category_filter = request.args.get("category", "all")
    query = Notification.query.filter_by(user_id=current_user.id)
    if category_filter in Notification.VALID_CATEGORIES:
        query = query.filter_by(category=category_filter)
    notifications = query.order_by(Notification.created_at.desc()).limit(60).all()
    unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

    return render_template(
        "notifications.html",
        patient=patient,
        accessible_patients=accessible_patients,
        notifications=notifications,
        unread_count=unread_count,
        category_filter=category_filter,
        thresholds=patient.get_thresholds() if patient else {},
    )
