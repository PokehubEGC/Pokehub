from flask_wtf import FlaskForm
from wtforms import BooleanField, FieldList, FormField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import URL, DataRequired, Optional

from app.features.dataset.forms import AuthorForm
from app.features.dataset.models import PublicationType


class PokehubModelForm(FlaskForm):
    json_filename = StringField("JSON Filename", validators=[DataRequired()])
    title = StringField("Title", validators=[Optional()])
    desc = TextAreaField("Description", validators=[Optional()])

    class Meta:
        csrf = False


class PokehubDatasetForm(FlaskForm):
    title = StringField("Title", validators=[DataRequired()])
    desc = TextAreaField("Description", validators=[DataRequired()])
    publication_type = SelectField(
        "Publication type",
        choices=[(pt.value, pt.name.replace("_", " ").title()) for pt in PublicationType],
        validators=[DataRequired()],
    )
    publication_doi = StringField("Publication DOI", validators=[Optional(), URL()])
    dataset_doi = StringField("Dataset DOI", validators=[Optional(), URL()])
    tags = StringField("Tags (separated by commas)")
    authors = FieldList(FormField(AuthorForm))
    pokehub_models = FieldList(FormField(PokehubModelForm), min_entries=1)
    dataset_anonymous = BooleanField("Is the dataset anonymous?")

    submit = SubmitField("Submit")


PokehubForm = PokehubDatasetForm
