from django import forms

from .models import Task


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title", "project", "is_done"]

    def clean_title(self):
        title = self.cleaned_data["title"]

        if len(title) < 3:
            raise forms.ValidationError(
                "任务标题至少需要 3 个字符。"
            )

        return title
