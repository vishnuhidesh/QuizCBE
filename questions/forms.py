from django import forms
from .models import AnswerOption, Question


class QuestionForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = [
            "category",
            "question_type",
            "text",
            "image",
            "correct_answer_text",
            "numerical_tolerance",
            "explanation",
            "marks",
            "negative_marks",
            "time_limit_seconds",
            "difficulty",
            "order",
            "is_bank_question",
        ]
        widgets = {
            "text": forms.Textarea(attrs={"rows": 3, "placeholder": "Enter the question prompt..."}),
            "explanation": forms.Textarea(attrs={"rows": 2, "placeholder": "Explanation shown when answer is revealed..."}),
            "correct_answer_text": forms.TextInput(attrs={"placeholder": "e.g., PostgreSQL|Postgres or 42"}),
        }


class BulkImportForm(forms.Form):
    file = forms.FileField(help_text="Upload a .csv or .xlsx file")
