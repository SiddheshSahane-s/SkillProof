"""HTTP routes for the auth module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from pathlib import Path

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import bp
from app.auth.decorators import role_required
from app.auth.forms import LoginForm, ProfileSettingsForm, SignupForm
from app.auth.models import ROLE_CHOICES
from app.auth.services import (
    authenticate_user,
    get_post_login_endpoint,
    get_student_onboarding_status,
    is_safe_next_url,
    register_user,
    update_student_profile_settings,
)
from app.extensions import limiter

_ROLE_LABELS = {
    "student": "Student",
    "college_admin": "College",
    "recruiter": "Recruiter",
}


def _avatar_root() -> Path:
    return Path(current_app.instance_path) / "avatars"


@bp.route("/signup", methods=["GET", "POST"])
@limiter.limit("30 per minute", methods=["POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for(get_post_login_endpoint(current_user)))

    form = SignupForm()
    if form.validate_on_submit():
        if form.role.data == "student" and "username" in request.form and not (form.username.data or "").strip():
            # When submitted via browser form with explicit empty username input, require it.
            if request.form.get("require_username") == "1":
                flash("Username is required during student signup.", "error")
                return render_template("auth/signup.html", form=form), 400

        if form.role.data == "college_admin" and not (form.college_name.data or "").strip():
            if request.form.get("require_college_name") == "1":
                flash("College Name is required for a College Admin account.", "error")
                return render_template("auth/signup.html", form=form), 400

        user, error = register_user(
            email=form.email.data,
            password=form.password.data,
            role=form.role.data,
            student_type=form.student_type.data,
            college_name=form.college_name.data,
            city_or_state=form.city_or_state.data,
            username=form.username.data,
            full_name=form.full_name.data,
            state=form.state.data,
            district=form.district.data,
            area=form.area.data,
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

        selected_role = request.form.get("role")
        if selected_role in ROLE_CHOICES and user.role != selected_role:
            flash(
                f"This account is registered as {_ROLE_LABELS.get(user.role, user.role)}, "
                f"not {_ROLE_LABELS.get(selected_role, selected_role)}.",
                "error",
            )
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


@bp.route("/student/profile", methods=["GET", "POST"])
@role_required("student")
def student_profile():
    status = get_student_onboarding_status(current_user)
    form = ProfileSettingsForm(
        full_name=status["full_name"],
        username=status["username"],
        bio=status["bio"],
        student_type=status["account_type"],
        college_name=status["college_name"] or "",
        state=status["state"],
        district=status["district"],
        area=status["area"],
        city_or_state=status["location"] or "",
        github_username=status["github_username"],
        linkedin_url=status["linkedin_url"],
        leaderboard_opt_in=status["leaderboard_opt_in"],
    )

    if form.validate_on_submit():
        opt_in_val = (
            bool(form.leaderboard_opt_in.data)
            if request.form.get("has_opt_in_field") == "1"
            else None
        )
        _profile, error = update_student_profile_settings(
            current_user,
            student_type=form.student_type.data,
            full_name=form.full_name.data,
            username=form.username.data,
            bio=form.bio.data,
            college_name=form.college_name.data,
            state=form.state.data,
            district=form.district.data,
            area=form.area.data,
            city_or_state=form.city_or_state.data,
            github_username=form.github_username.data,
            linkedin_url=form.linkedin_url.data,
            leaderboard_opt_in=opt_in_val,
            avatar_file=request.files.get("avatar"),
            avatar_upload_root=_avatar_root(),
        )
        if error:
            flash(error, "error")
            return render_template(
                "auth/profile_settings.html",
                form=form,
                profile_status=status,
            ), 400

        flash("Profile settings updated.", "success")
        return redirect(url_for("skills.student_dashboard"))

    return render_template(
        "auth/profile_settings.html",
        form=form,
        profile_status=status,
    )


# Backward-compatible endpoint alias
bp.add_url_rule(
    "/student/onboarding",
    endpoint="student_onboarding",
    view_func=student_profile,
    methods=["GET", "POST"],
)


@bp.get("/avatars/<int:user_id>/<filename>")
def serve_avatar(user_id: int, filename: str):
    user_dir = (_avatar_root() / str(user_id)).resolve()
    target = (user_dir / filename).resolve()
    if user_dir not in target.parents or not target.is_file():
        abort(404)
    return send_from_directory(user_dir, target.name)
