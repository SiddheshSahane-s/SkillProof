"""HTTP and JSON API routes for the evidence module.

Routes handle HTTP, validation, and rendering only; business logic belongs in services.py.
"""

import secrets
from pathlib import Path

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import current_user

from app.auth.decorators import role_required
from app.evidence import bp
from app.evidence.services import (
    build_github_oauth_url,
    exchange_github_code,
    extract_uploaded_project_files,
    fetch_github_repos,
    fetch_github_user,
    generate_signed_upload_token,
    get_assessment_for_skill,
    record_assessment_event,
    submit_assessment,
    submit_certificate_evidence,
    submit_github_evidence,
    submit_project_evidence,
    verify_signed_upload_token,
)
from app.extensions import db, limiter
from app.skills.models import Skill, UserSkill


def _proctor_session_key(skill_id: int) -> str:
    return f"assessment_proctor_{skill_id}"


def _spec_session_key(skill_id: int) -> str:
    return f"assessment_spec_{skill_id}"


def _get_student_listed_skills(user_id: int) -> list[Skill]:
    return (
        db.session.query(Skill)
        .join(UserSkill, UserSkill.skill_id == Skill.id)
        .filter(UserSkill.user_id == user_id)
        .order_by(Skill.domain.asc(), Skill.name.asc())
        .all()
    )


def _student_has_skill(user_id: int, skill_id: int | None) -> bool:
    if skill_id is None:
        return False
    return db.session.get(UserSkill, (user_id, skill_id)) is not None


def _upload_root() -> Path:
    return Path(current_app.instance_path) / "uploads"


@bp.get("/student/test/<int:skill_id>")
@role_required("student")
def student_assessment(skill_id: int):
    assessment = get_assessment_for_skill(skill_id, use_llm=True)
    if assessment is None:
        abort(404)
    session[_spec_session_key(skill_id)] = assessment
    session[_proctor_session_key(skill_id)] = {
        "tab_changes": 0,
        "multi_face_events": 0,
        "zero_face_events": 0,
        "webcam_opted_in": False,
        "should_skip": False,
    }
    return render_template("student/assessment.html", assessment=assessment)


@bp.post("/api/assessments/<int:skill_id>/event")
@role_required("student")
def assessment_event(skill_id: int):
    if get_assessment_for_skill(skill_id) is None:
        return jsonify({"error": "Skill not found"}), 404

    payload = request.get_json(silent=True) or {}
    event_type = str(payload.get("event_type", "")).strip()
    if event_type not in ("tab_change", "face_count", "webcam_opt_in"):
        return jsonify({"error": "Unsupported event_type"}), 400

    key = _proctor_session_key(skill_id)
    result = record_assessment_event(
        session.get(key), event_type, payload.get("value")
    )
    session[key] = result["state"]
    session.modified = True
    return jsonify(result), 200


@bp.post("/api/assessments/<int:skill_id>/submit")
@role_required("student")
def assessment_submit(skill_id: int):
    if get_assessment_for_skill(skill_id) is None:
        return jsonify({"error": "Skill not found"}), 404

    payload = request.get_json(silent=True) or {}
    key = _proctor_session_key(skill_id)
    proctor_state = session.pop(key, {})
    spec_override = session.pop(_spec_session_key(skill_id), None)
    result = submit_assessment(
        current_user.id,
        skill_id,
        mcq_answers=payload.get("mcq_answers") or {},
        coding_answer=payload.get("coding_answer") or "",
        proctoring_state=proctor_state,
        skipped=bool(payload.get("skipped", False)),
        spec_override=spec_override,
    )
    return jsonify(result), 200


@bp.get("/student/evidence")
@role_required("student")
def student_evidence():
    skills = _get_student_listed_skills(current_user.id)
    github_login = session.get("github_login")
    if not github_login and current_user.student_profile and current_user.student_profile.github_username:
        github_login = current_user.student_profile.github_username
        session["github_login"] = github_login
    github_token = session.get("github_token")
    github_repos = []
    if github_login:
        try:
            github_repos = fetch_github_repos(github_login, token=github_token)
        except Exception:
            github_repos = []

    oauth_enabled = bool(
        current_app.config.get("GITHUB_CLIENT_ID")
        and current_app.config.get("GITHUB_CLIENT_SECRET")
    )
    return render_template(
        "student/evidence.html",
        skills=skills,
        github_login=github_login,
        github_repos=github_repos,
        github_oauth_enabled=oauth_enabled,
    )


@bp.post("/student/evidence/github-connect")
@role_required("student")
def github_connect():
    username = (request.form.get("github_username") or "").strip()
    if not username:
        flash("Enter a GitHub username to connect.", "warning")
    else:
        session["github_login"] = username
        flash(f"Connected GitHub handle '{username}'.", "success")
    return redirect(url_for("evidence.student_evidence"))


@bp.get("/evidence/github/oauth")
@role_required("student")
def github_oauth_start():
    client_id = current_app.config.get("GITHUB_CLIENT_ID", "")
    client_secret = current_app.config.get("GITHUB_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        flash("GitHub OAuth is not configured; enter your GitHub handle instead.", "info")
        return redirect(url_for("evidence.student_evidence"))

    state = secrets.token_urlsafe(24)
    session["github_oauth_state"] = state
    redirect_uri = url_for("evidence.github_oauth_callback", _external=True)
    return redirect(build_github_oauth_url(client_id, redirect_uri, state))


@bp.get("/evidence/github/callback")
@role_required("student")
def github_oauth_callback():
    expected_state = session.pop("github_oauth_state", None)
    if not expected_state or request.args.get("state") != expected_state:
        flash("Invalid GitHub OAuth state.", "error")
        return redirect(url_for("evidence.student_evidence"))

    code = request.args.get("code", "")
    if not code:
        flash("GitHub authorization was cancelled.", "warning")
        return redirect(url_for("evidence.student_evidence"))

    client_id = current_app.config.get("GITHUB_CLIENT_ID", "")
    client_secret = current_app.config.get("GITHUB_CLIENT_SECRET", "")
    redirect_uri = url_for("evidence.github_oauth_callback", _external=True)
    try:
        token = exchange_github_code(client_id, client_secret, code, redirect_uri)
        login_handle = fetch_github_user(token) if token else None
    except Exception:
        flash("Failed to complete GitHub OAuth.", "error")
        return redirect(url_for("evidence.student_evidence"))

    if token and login_handle:
        session["github_token"] = token
        session["github_login"] = login_handle
        flash(f"Connected GitHub account @{login_handle}.", "success")
    else:
        flash("Could not retrieve GitHub profile.", "error")
    return redirect(url_for("evidence.student_evidence"))


@bp.post("/student/evidence/github")
@role_required("student")
def submit_github_form():
    skill_id = request.form.get("skill_id", type=int)
    if not _student_has_skill(current_user.id, skill_id):
        flash("Please add this skill in My Skills before submitting evidence for it.", "error")
        return redirect(url_for("evidence.student_evidence"))

    repo_full_name = request.form.get("repo_full_name", "")
    github_login = session.get("github_login") or request.form.get("github_login", "")
    result, error = submit_github_evidence(
        current_user.id,
        skill_id,
        repo_full_name=repo_full_name,
        github_login=github_login,
        token=session.get("github_token"),
        defer_points_until_viva=True,
    )
    if error:
        flash(error, "error")
        return redirect(url_for("evidence.student_evidence"))

    flash(
        "Repository analyzed! Complete the 3-question viva (70/100+) to earn points based on your codebase quality.",
        "info",
    )
    return redirect(url_for("integrity.student_viva", evidence_id=result["evidence_id"]))


@bp.post("/api/evidence/github")
@role_required("student")
@limiter.limit("60 per minute")
def api_submit_github():
    payload = request.get_json(silent=True) or {}
    skill_id = payload.get("skill_id")
    if not isinstance(skill_id, int):
        return jsonify({"error": "Integer skill_id is required"}), 400

    github_login = payload.get("github_login") or session.get("github_login") or ""
    result, error = submit_github_evidence(
        current_user.id,
        skill_id,
        repo_full_name=payload.get("repo_full_name", ""),
        github_login=github_login,
        token=session.get("github_token"),
        commits_override=payload.get("commits"),
        viva_passed=bool(payload.get("viva_passed", False)),
    )
    if error:
        return jsonify({"error": error}), 400
    return jsonify(result), 201


@bp.post("/student/evidence/certificate")
@role_required("student")
def submit_certificate_form():
    skill_id = request.form.get("skill_id", type=int)
    if not _student_has_skill(current_user.id, skill_id):
        flash("Please add this skill in My Skills before submitting evidence for it.", "error")
        return redirect(url_for("evidence.student_evidence"))

    result, error = submit_certificate_evidence(
        current_user.id,
        skill_id,
        file_storage=request.files.get("file"),
        title=request.form.get("title", ""),
        issuer=request.form.get("issuer", ""),
        notes=request.form.get("notes", ""),
        upload_root=_upload_root(),
        defer_points_until_viva=True,
        strict_validation=True,
    )
    if error:
        flash(error, "error")
        return redirect(url_for("evidence.student_evidence"))
    flash(
        "Certificate analyzed! Complete the 3-question viva (70/100+) to earn your points.",
        "info",
    )
    return redirect(url_for("integrity.student_viva", evidence_id=result["evidence_id"]))


@bp.post("/api/evidence/certificate")
@role_required("student")
@limiter.limit("60 per minute")
def api_submit_certificate():
    skill_id = request.form.get("skill_id", type=int)
    if skill_id is None:
        return jsonify({"error": "Integer skill_id is required"}), 400

    result, error = submit_certificate_evidence(
        current_user.id,
        skill_id,
        file_storage=request.files.get("file"),
        title=request.form.get("title", ""),
        issuer=request.form.get("issuer", ""),
        notes=request.form.get("notes", ""),
        upload_root=_upload_root(),
    )
    if error:
        return jsonify({"error": error}), 400
    return jsonify(result), 201


@bp.post("/student/evidence/project")
@role_required("student")
def submit_project_form():
    skill_id = request.form.get("skill_id", type=int)
    if not _student_has_skill(current_user.id, skill_id):
        flash("Please add this skill in My Skills before submitting evidence for it.", "error")
        return redirect(url_for("evidence.student_evidence"))

    uploaded_files = extract_uploaded_project_files(request.files.getlist("project_files"))
    result, error = submit_project_evidence(
        current_user.id,
        skill_id,
        title=request.form.get("title", ""),
        description=request.form.get("description", ""),
        project_url=request.form.get("project_url", ""),
        project_files=uploaded_files,
        defer_points_until_viva=True,
    )
    if error:
        flash(error, "error")
        return redirect(url_for("evidence.student_evidence"))
    flash(
        "Project analyzed! Complete the 3-question viva (70/100+) to unlock your points.",
        "info",
    )
    return redirect(url_for("integrity.student_viva", evidence_id=result["evidence_id"]))


@bp.post("/api/evidence/project")
@role_required("student")
@limiter.limit("60 per minute")
def api_submit_project():
    payload = request.get_json(silent=True) or {}
    skill_id = payload.get("skill_id")
    if not isinstance(skill_id, int):
        return jsonify({"error": "Integer skill_id is required"}), 400

    result, error = submit_project_evidence(
        current_user.id,
        skill_id,
        title=payload.get("title", ""),
        description=payload.get("description", ""),
        project_url=payload.get("project_url", ""),
        viva_passed=bool(payload.get("viva_passed", False)),
    )
    if error:
        return jsonify({"error": error}), 400
    return jsonify(result), 201


@bp.post("/api/evidence/signed-upload-url")
@role_required("student")
@limiter.limit("60 per minute")
def api_signed_upload_url():
    payload = request.get_json(silent=True) or {}
    filename = str(payload.get("filename") or "")
    action = str(payload.get("action") or "download")
    token, error = generate_signed_upload_token(
        current_user.id, filename, action=action
    )
    if error:
        return jsonify({"error": error}), 400
    return (
        jsonify(
            {
                "token": token,
                "url": url_for("evidence.access_signed_upload", token=token),
                "expires_in_seconds": int(
                    current_app.config.get("SIGNED_URL_MAX_AGE_SECONDS", 900)
                ),
            }
        ),
        201,
    )


@bp.get("/evidence/uploads/<token>")
@role_required("student")
def access_signed_upload(token: str):
    max_age = int(current_app.config.get("SIGNED_URL_MAX_AGE_SECONDS", 900))
    data = verify_signed_upload_token(token, max_age=max_age)
    if data is None:
        abort(404)
    if int(data["user_id"]) != current_user.id:
        abort(403)

    user_dir = (_upload_root() / str(current_user.id)).resolve()
    target = (user_dir / data["filename"]).resolve()
    if user_dir not in target.parents or not target.is_file():
        abort(404)
    return send_from_directory(user_dir, target.name, as_attachment=True)
