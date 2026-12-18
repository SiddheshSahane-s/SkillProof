"""Flask-WTF forms for authentication and student profile settings."""

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField
from wtforms import (
    BooleanField,
    PasswordField,
    RadioField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, Length, Optional

from app.locations import DEFAULT_DISTRICT, DEFAULT_STATE, get_area_choices


class SignupForm(FlaskForm):
    """User registration form with student profile details, college, and Pune area."""

    email = StringField(
        "Email",
        validators=[DataRequired(), Email(), Length(max=255)],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(min=8, max=128)],
    )
    role = SelectField(
        "Account Role",
        choices=[
            ("student", "Student / Learner"),
            ("recruiter", "Recruiter"),
            ("college_admin", "College Admin"),
        ],
        default="student",
        validators=[DataRequired()],
    )
    full_name = StringField(
        "Full Name",
        validators=[Optional(), Length(max=120)],
    )
    username = StringField(
        "Username",
        validators=[Optional(), Length(min=3, max=64)],
    )
    student_type = SelectField(
        "Learner Type",
        choices=[
            ("independent", "Independent learner"),
            ("college", "College student"),
        ],
        default="independent",
        validators=[Optional()],
    )
    college_name = StringField(
        "College Name (optional)",
        validators=[Optional(), Length(max=255)],
    )
    state = SelectField(
        "State",
        choices=[(DEFAULT_STATE, DEFAULT_STATE)],
        default=DEFAULT_STATE,
        validators=[Optional()],
    )
    district = SelectField(
        "District",
        choices=[(DEFAULT_DISTRICT, DEFAULT_DISTRICT)],
        default=DEFAULT_DISTRICT,
        validators=[Optional()],
    )
    area = SelectField(
        "Pune Area",
        choices=get_area_choices(),
        default="",
        validators=[Optional()],
    )
    city_or_state = StringField(
        "Location Summary (optional)",
        validators=[Optional(), Length(max=255)],
    )
    submit = SubmitField("Create Account")


class LoginForm(FlaskForm):
    """Email, password, and account role login form."""

    role = RadioField(
        "Sign in as",
        choices=[
            ("student", "Student"),
            ("college_admin", "College"),
            ("recruiter", "Recruiter"),
        ],
        default="student",
        validators=[Optional()],
    )
    email = StringField(
        "Email",
        validators=[DataRequired(), Email(), Length(max=255)],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired()],
    )
    submit = SubmitField("Log In")


class ProfileSettingsForm(FlaskForm):
    """Full student profile settings form (photo, name, links, college, Pune area)."""

    full_name = StringField(
        "Full Name",
        validators=[Optional(), Length(max=120)],
    )
    username = StringField(
        "Username",
        validators=[Optional(), Length(min=3, max=64)],
    )
    bio = TextAreaField(
        "Bio / Headline",
        validators=[Optional(), Length(max=500)],
    )
    avatar = FileField(
        "Profile Photo (PNG / JPG / WEBP, max 5 MB)",
        validators=[
            Optional(),
            FileAllowed(["png", "jpg", "jpeg", "webp"], "Images only (PNG, JPG, WEBP)."),
        ],
    )
    student_type = SelectField(
        "Learner Type",
        choices=[
            ("independent", "Independent learner"),
            ("college", "College student"),
        ],
        validators=[DataRequired()],
    )
    college_name = StringField(
        "College Name (optional)",
        validators=[Optional(), Length(max=255)],
    )
    state = SelectField(
        "State",
        choices=[(DEFAULT_STATE, DEFAULT_STATE)],
        default=DEFAULT_STATE,
        validators=[Optional()],
    )
    district = SelectField(
        "District",
        choices=[(DEFAULT_DISTRICT, DEFAULT_DISTRICT)],
        default=DEFAULT_DISTRICT,
        validators=[Optional()],
    )
    area = SelectField(
        "Pune Area",
        choices=get_area_choices(),
        default="",
        validators=[Optional()],
    )
    city_or_state = StringField(
        "City / State",
        validators=[Optional(), Length(max=255)],
    )
    github_username = StringField(
        "GitHub Username",
        validators=[Optional(), Length(max=120)],
    )
    linkedin_url = StringField(
        "LinkedIn URL",
        validators=[Optional(), Length(max=255)],
    )
    leaderboard_opt_in = BooleanField(
        "Show me on public leaderboards",
        default=True,
    )
    submit = SubmitField("Save Profile Settings")


StudentOnboardingForm = ProfileSettingsForm
