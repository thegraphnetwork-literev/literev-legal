from __future__ import annotations

from typing import cast

from django import forms
from django.core.exceptions import ValidationError


class HistoricalForm(forms.Form):
    search = forms.CharField(
        max_length=4096,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Historical search keywords",
            }
        ),
        label="",
        required=False,
        empty_value="",
    )

    def clean_search(self) -> str:
        data = super().clean() or {}

        if not data:
            raise ValidationError("Form data is empty.")

        search = data.get("search", "")

        # TODO: Check if this will be neccesary
        # historical search do not need to check
        # for boolean operators and forbidden characters
        # check, error = error_parsing_historical(search)
        # if not check:
        #     raise ValidationError(error)

        return cast(str, search)
