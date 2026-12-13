import re
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, SelectField, DateField, TextAreaField, FloatField
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional


def validate_password_strength(password: str) -> str | None:
    """Validate password complexity requirements; returns error message or None if valid."""
    if not password or len(password) < 8:
        return "New password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return "New password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "New password must include at least one lowercase letter."
    if not re.search(r"[0-9]", password):
        return "New password must include at least one number."
    if not re.search(r"[^A-Za-z0-9]", password):
        return "New password must include at least one special character."
    return None


class LoginForm(FlaskForm):
    email = StringField("Email Address", validators=[DataRequired(), Email(), Length(max=150)])
    password = PasswordField("Password", validators=[DataRequired()])
    remember_me = BooleanField("Remember Me")


class RegisterForm(FlaskForm):
    full_name = StringField("Full Name", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Email Address", validators=[DataRequired(), Email(), Length(max=150)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=8, max=128)])
    confirm_password = PasswordField(
        "Confirm Password",
        validators=[DataRequired(), EqualTo("password", message="Passwords must match.")],
    )
    date_of_birth = DateField("Date of Birth", validators=[Optional()], format="%Y-%m-%d")
    phone_number = StringField("Phone Number", validators=[DataRequired(), Length(min=6, max=30)])
    emergency_contact = StringField("Emergency Contact", validators=[DataRequired(), Length(min=3, max=150)])
    role = SelectField(
        "Account Type",
        choices=[
            ("patient", "Patient"),
            ("doctor", "Doctor"),
            ("caregiver", "Caregiver"),
            ("admin", "Administrator"),
        ],
        validators=[DataRequired()],
    )


class ForgotPasswordForm(FlaskForm):
    email = StringField("Registered Email Address", validators=[DataRequired(), Email(), Length(max=150)])
    emergency_contact = StringField("Emergency Contact Verification", validators=[DataRequired(), Length(min=3, max=150)])
    new_password = PasswordField("New Password", validators=[DataRequired(), Length(min=8, max=128)])
    confirm_password = PasswordField(
        "Confirm New Password",
        validators=[DataRequired(), EqualTo("new_password", message="Passwords must match.")],
    )


class ProfileForm(FlaskForm):
    full_name = StringField("Full Name", validators=[DataRequired(), Length(min=2, max=120)])
    phone_number = StringField("Phone Number", validators=[Optional(), Length(max=30)])
    emergency_contact = StringField("Emergency Contact", validators=[Optional(), Length(max=150)])
    blood_group = StringField("Blood Group", validators=[Optional(), Length(max=10)])
    height_cm = FloatField("Height (cm)", validators=[Optional()])
    weight_kg = FloatField("Weight (kg)", validators=[Optional()])
    mobility_level = StringField("Mobility Level", validators=[Optional(), Length(max=60)])
    primary_condition = TextAreaField("Mobility / Rehab Context", validators=[Optional(), Length(max=200)])
    physician_name = StringField("Supervising Physician", validators=[Optional(), Length(max=120)])
    physician_contact = StringField("Physician Contact", validators=[Optional(), Length(max=80)])


class ChangeEmailForm(FlaskForm):
    new_email = StringField("New Email Address", validators=[DataRequired(), Email(), Length(max=150)])
    current_password = PasswordField("Current Password", validators=[DataRequired()])


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current Password", validators=[DataRequired()])
    new_password = PasswordField("New Password", validators=[DataRequired(), Length(min=8, max=128)])
    confirm_new_password = PasswordField(
        "Confirm New Password",
        validators=[DataRequired(), EqualTo("new_password", message="New passwords must match.")],
    )
