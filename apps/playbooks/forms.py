from django import forms

from apps.playbooks.domain.text import normalize_content


class DocumentForm(forms.Form):
    """The edit page of the playbook (and of a role, K44.4). The length
    limit is the domain's (ContentTooLong), so the page can keep the text
    and name both numbers."""

    # strip=False: leading spaces and blank lines mean something in Markdown.
    content = forms.CharField(required=False, strip=False)
    base_version = forms.IntegerField(min_value=0)

    def clean_content(self) -> str:
        # Browsers send a textarea's line breaks as \r\n: normalized here so
        # the counter, the preview and a 422 count what would be saved.
        content: str = self.cleaned_data["content"]
        return normalize_content(content)


class RestoreForm(forms.Form):
    base_version = forms.IntegerField(min_value=0)


class HistoryQuery(forms.Form):
    """`?before=<version>`: the next page of the history."""

    before = forms.IntegerField(min_value=1, required=False)
