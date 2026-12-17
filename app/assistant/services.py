"""Business logic for the assistant module.

Golden Rule 3: Formulas compute; the LLM only explains computed JSON results.
"""

import json
import os

from flask import current_app, has_app_context


def _build_deterministic_explanation(report: dict, question: str = "") -> str:
    """Build an accurate natural-language explanation strictly from computed JSON."""
    role = report.get("role") or "target role"
    role_fit_pct = report.get("role_fit_pct", 0.0)
    jobs_analyzed = report.get("jobs_analyzed", 0)
    gaps = report.get("gaps") or []
    learning_order = report.get("learning_order") or []
    strengths = report.get("strengths") or []

    if jobs_analyzed == 0:
        return (
            f"No job descriptions were found for '{role}'. "
            "Load job descriptions first so SkillProof can compute demand and role fit."
        )

    lines = [
        f"For {role} (across {jobs_analyzed} analyzed job descriptions), your deterministic role-fit is {role_fit_pct}%.",
    ]

    if strengths:
        top_strengths = ", ".join(
            f"{s['skill_name']} ({s['verified_status_label']})"
            for s in strengths[:3]
        )
        lines.append(f"Verified strengths contributing to your score: {top_strengths}.")
    else:
        lines.append(
            "You currently have no verified skills matching this role's requirements (unverified skills count as level 0.0)."
        )

    if not gaps:
        lines.append("All required skills for this role are fully verified (0.0 remaining gap).")
        return " ".join(lines)

    top_gap = gaps[0]
    lines.append(
        f"Your largest skill gap is {top_gap['skill_name']} "
        f"(demand {top_gap['demand_pct']}%, current status {top_gap['verified_status_label']}, gap {top_gap['gap']})."
    )

    if learning_order:
        steps_text = " -> ".join(
            f"{step['learning_step']}. {step['skill_name']}"
            for step in learning_order[:5]
        )
        lines.append(f"Recommended prerequisite-ordered roadmap: {steps_text}.")
        first_step = learning_order[0]
        project = first_step.get("suggested_project")
        if project:
            lines.append(
                f"Start with {first_step['skill_name']} via project \"{project['title']}\": {project['summary']}"
            )

    if question and question.strip():
        lines.append(
            f"(Answering your question \"{question.strip()}\" based strictly on the computed gap report above.)"
        )

    return " ".join(lines)


def explain_computed_report(
    report: dict,
    *,
    question: str = "",
    use_llm: bool = True,
) -> dict:
    """Explain an already-computed gap report JSON without altering any numbers."""
    if not isinstance(report, dict) or "role_fit_pct" not in report or "gaps" not in report:
        raise ValueError("A valid computed gap report JSON is required.")

    mode = "deterministic"
    explanation = None

    if use_llm:
        from app.llm_client import chat_completion

        compact_report = {
            "role": report.get("role"),
            "jobs_analyzed": report.get("jobs_analyzed"),
            "role_fit_pct": report.get("role_fit_pct"),
            "verified_skills_used": report.get("verified_skills_used"),
            "top_gaps": [
                {
                    "skill_name": g["skill_name"],
                    "demand_pct": g["demand_pct"],
                    "verified_status": g["verified_status_label"],
                    "gap": g["gap"],
                    "prerequisites": g.get("prerequisites", []),
                    "suggested_project": (g.get("suggested_project") or {}).get("title"),
                }
                for g in (report.get("gaps") or [])[:6]
            ],
            "learning_order": [
                f"{step['learning_step']}. {step['skill_name']}"
                for step in (report.get("learning_order") or [])[:6]
            ],
        }
        user_prompt = (
            f"Computed JSON report:\n{json.dumps(compact_report)}\n\n"
            f"Student question: {question.strip() or 'Explain my role fit and what to do next.'}"
        )
        text = chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are SkillProof's career explanation assistant. "
                        "You MUST ONLY explain the provided computed JSON report. "
                        "Never invent, estimate, or recalculate any percentages, scores, gaps, or rankings."
                    ),
                },
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
        )
        if text:
            explanation = text
            mode = "llm"

    if explanation is None:
        explanation = _build_deterministic_explanation(report, question=question)

    top_actions = [
        {
            "step": step["learning_step"],
            "skill_name": step["skill_name"],
            "project_title": (step.get("suggested_project") or {}).get("title"),
        }
        for step in (report.get("learning_order") or [])[:3]
    ]

    return {
        "mode": mode,
        "role": report.get("role"),
        "role_fit_pct": report.get("role_fit_pct"),
        "explanation": explanation,
        "top_actions": top_actions,
    }
