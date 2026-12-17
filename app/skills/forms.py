"""Flask-WTF forms for the skills module."""

from flask_wtf import FlaskForm
from wtforms import SelectField, SubmitField
from wtforms.validators import DataRequired


class AddSkillForm(FlaskForm):
    """Form for adding an ontology skill to a student's profile as Unverified."""

    skill_id = SelectField(
        "Skill",
        coerce=int,
        validators=[DataRequired()],
    )
    submit = SubmitField("Add Skill")
