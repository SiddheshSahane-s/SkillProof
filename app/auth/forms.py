"""Flask-WTF forms for authentication and student onboarding."""

from flask_wtf import FlaskForm
from wtforms import PasswordField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Email, Length, Optional


class SignupForm(FlaskForm):
    """User registration form with student type, optional college, and location."""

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
    city_or_state = StringField(
        "City / State (self-declared)",
        validators=[Optional(), Length(max=255)],
    )
    username = StringField(
        "Public Handle (optional)",
        validators=[Optional(), Length(min=3, max=64)],
    )
    submit = SubmitField("Create Account")


class LoginForm(FlaskForm):
    """Email and password login form."""

    email = StringField(
        "Email",
        validators=[DataRequired(), Email(), Length(max=255)],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired()],
    )
    submit = SubmitField("Log In")


class StudentOnboardingForm(FlaskForm):
    """Update optional college linking and self-declared city/state location."""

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
    city_or_state = StringField(
        "City / State (self-declared, low trust)",
        validators=[Optional(), Length(max=255)],
    )
    submit = SubmitField("Save Onboarding Settings")
