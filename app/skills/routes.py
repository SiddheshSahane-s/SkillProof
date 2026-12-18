"""HTTP routes for the skills module.

Routes handle HTTP and rendering only; business logic belongs in services.py.
"""

from flask import flash, redirect, render_template, url_for
from flask_login import current_user

from app.auth.decorators import role_required
from app.auth.services import get_student_onboarding_status
from app.recruiter.services import get_student_contact_requests
from app.scoring.services import get_user_points_summary
from app.skills import bp
from app.skills.forms import AddSkillForm
from app.skills.services import (
    POINT_INCREASE_GUIDE,
    add_user_skill,
    get_available_skills_for_user,
    get_student_dashboard_charts,
    get_student_dashboard_summary,
    get_student_skills_with_timeline,
)


@bp.get("/student/dashboard")
@role_required("student")
def student_dashboard():
    onboarding_status = get_student_onboarding_status(current_user)
    skill_summary = get_student_dashboard_summary(current_user.id)
    points_summary = get_user_points_summary(current_user.id)
    contact_requests = get_student_contact_requests(current_user.id)
    chart_data = get_student_dashboard_charts(skill_summary, points_summary)
    return render_template(
        "student/dashboard.html",
        onboarding_status=onboarding_status,
        skill_summary=skill_summary,
        points_summary=points_summary,
        contact_requests=contact_requests,
        chart_data=chart_data,
    )


@bp.route("/student/skills", methods=["GET", "POST"])
@role_required("student")
def student_skills():
    available = get_available_skills_for_user(current_user.id)
    form = AddSkillForm()
    form.skill_id.choices = [
        (skill.id, f"{skill.name} ({skill.domain})") for skill in available
    ]

    if form.validate_on_submit():
        user_skill, error = add_user_skill(current_user.id, form.skill_id.data)
        if error:
            flash(error, "warning" if user_skill else "error")
        else:
            flash("Skill added as Unverified.", "success")
        return redirect(url_for("skills.student_skills"))

    skills_timeline = get_student_skills_with_timeline(current_user.id)
    return render_template(
        "student/skills.html",
        form=form,
        available_count=len(available),
        skills_timeline=skills_timeline,
        point_guide=POINT_INCREASE_GUIDE,
    )
