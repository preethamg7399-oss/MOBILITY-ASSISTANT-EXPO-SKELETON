from flask import Blueprint, render_template, redirect, url_for, flash, request, session
from flask_login import login_user, logout_user, login_required, current_user
from app.extensions import db
from app.forms import LoginForm, RegisterForm, ForgotPasswordForm
from app.models import User, Patient, Notification
from app.services.auth_service import can_access_patient

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/")
def landing():
    return render_template("landing.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(form.password.data):
            flash("Invalid email address or password.", "danger")
            return render_template("login.html", form=form), 401
        if not user.is_active_account:
            flash("This account has been deactivated by an administrator.", "warning")
            return render_template("login.html", form=form), 403

        login_user(user, remember=form.remember_me.data)
        session.pop("active_patient_id", None)
        next_page = request.args.get("next")
        if next_page and next_page.startswith("/"):
            return redirect(next_page)
        return redirect(url_for("dashboard.index"))

    return render_template("login.html", form=form)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    form = RegisterForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "warning")
            return render_template("register.html", form=form), 400

        user = User(
            full_name=form.full_name.data.strip(),
            email=email,
            role=form.role.data,
            date_of_birth=form.date_of_birth.data,
            phone_number=form.phone_number.data.strip(),
            emergency_contact=form.emergency_contact.data.strip(),
        )
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.flush()

        if user.role == "patient":
            patient = Patient(
                user_id=user.id,
                patient_code=Patient.generate_next_patient_code(),
            )
            db.session.add(patient)

        db.session.add(
            Notification(
                user_id=user.id,
                title="Account Created",
                description="Welcome to Mobility Assistant – Auto Expo Calleton. Review your profile and threshold settings.",
                category="health",
                severity="info",
            )
        )
        db.session.commit()
        login_user(user)
        flash("Registration successful! Welcome to Mobility Assistant.", "success")
        return redirect(url_for("dashboard.index"))

    return render_template("register.html", form=form)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    form = ForgotPasswordForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()
        if not user or not user.emergency_contact or (
            form.emergency_contact.data.strip().lower() not in user.emergency_contact.lower()
        ):
            flash("Unable to verify account email and emergency contact details.", "danger")
            return render_template("forgot_password.html", form=form), 400

        user.set_password(form.new_password.data)
        db.session.commit()
        flash("Password updated successfully. You may now log in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("forgot_password.html", form=form)


@auth_bp.route("/logout", methods=["POST", "GET"])
@login_required
def logout():
    logout_user()
    session.pop("active_patient_id", None)
    flash("You have been signed out safely.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/switch-patient/<int:patient_id>", methods=["POST"])
@login_required
def switch_patient(patient_id: int):
    if not can_access_patient(current_user, patient_id):
        flash("You are not authorized to view that patient.", "danger")
        return redirect(url_for("dashboard.index")), 403
    session["active_patient_id"] = patient_id
    return redirect(request.referrer or url_for("dashboard.index"))
