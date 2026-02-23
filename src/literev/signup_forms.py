from django import forms
from django.conf import settings
from allauth.account.forms import SignupForm


class LegalSignupForm(SignupForm):
    secret_code = forms.CharField(
        max_length=100,
        label="Secret Code",
        widget=forms.PasswordInput(attrs={"placeholder": "Secret Code"}),
    )

    def clean_secret_code(self):
        code = self.cleaned_data.get("secret_code")
        if code != settings.SIGNUP_SECRET_CODE:
            raise forms.ValidationError("Invalid secret code.")
        return code

    def save(self, request):
        return super().save(request)
