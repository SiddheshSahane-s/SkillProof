"""HTTP routes for the auth module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import bp
from app.auth.decorators import role_required
from app.auth.forms import LoginForm, SignupForm, StudentOnboardingForm
from app.auth.services import (
    authenticate_user,
    get_post_login_endpoint,
    get_student_onboarding_status,
    is_safe_next_url,
    register_user,
    update_student_onboarding,
)
from app.extensions import limiter


@bp.route("/signup", methods=["GET", "POST"])
@limiter.limit("30 per minute", methods=["POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for(get_post_login_endpoint(current_user)))

    form = SignupForm()
    if form.validate_on_submit():
        user, error = register_user(
            email=form.email.data,
            password=form.password.data,
            role=form.role.data,
            student_type=form.student_type.data,
            college_name=form.college_name.data,
            city_or_state=form.city_or_state.data,
            username=form.username.data,
        )
        if error:
            flash(error, "error")
            return render_template("auth/signup.html", form=form), 400

        login_user(user)
        flash("Account created successfully.", "success")
        return redirect(url_for(get_post_login_endpoint(user)))

    return render_template("auth/signup.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("30 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for(get_post_login_endpoint(current_user)))

    form = LoginForm()
    if form.validate_on_submit():
        user = authenticate_user(form.email.data, form.password.data)
        if user is None:
            flash("Invalid email or password.", "error")
            return render_template("auth/login.html", form=form), 401

        login_user(user)
        flash("Welcome back.", "success")
        next_url = request.args.get("next")
        if is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for(get_post_login_endpoint(user)))

    return render_template("auth/login.html", form=form)


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@bp.route("/student/onboarding", methods=["GET", "POST"])
@role_required("student")
def student_onboarding():
    status = get_student_onboarding_status(current_user)
    form = StudentOnboardingForm(
        student_type=status["account_type"],
        college_name=status["college_name"] or "",
        city_or_state=status["location"] or "",
    )

    if form.validate_on_submit():
        update_student_onboarding(
            current_user,
            student_type=form.student_type.data,
            college_name=form.college_name.data,
            city_or_state=form.city_or_state.data,
        )
        flash("Onboarding settings updated.", "success")
        return redirect(url_for("skills.student_dashboard"))

    return render_template(
        "auth/onboarding.html",
        form=form,
        onboarding_status=status,
    )
