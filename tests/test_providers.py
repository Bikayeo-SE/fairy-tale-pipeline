"""G0 providers: a hand-made REST call to Google NL must carry the quota project when authenticating with a user's ADC."""

from types import SimpleNamespace as NS

from storyforge.comply import providers
from storyforge.core.config import ProviderCfg


def _install_fake_google_auth(monkeypatch, quota_project_id, default_project="proj-from-adc"):
    import google.auth
    import google.auth.transport.requests

    class Creds:
        token = "tok"

        def __init__(self):
            self.quota_project_id = quota_project_id

        def refresh(self, request):
            pass

    monkeypatch.setattr(google.auth, "default", lambda scopes=None: (Creds(), default_project))
    monkeypatch.setattr(google.auth.transport.requests, "Request", lambda: None)


def _nl(monkeypatch) -> providers.GoogleNLModerate:
    monkeypatch.setattr(providers, "load_settings", lambda: NS(gcp_project_id="proj-from-env", require_google_credentials=lambda: "ADC"))
    return providers.GoogleNLModerate(ProviderCfg(enabled=True, languages=["en"], timeout_s=5))


def test_google_nl_sends_quota_project_from_adc(monkeypatch):
    _install_fake_google_auth(monkeypatch, quota_project_id="proj-from-adc-file")
    h = _nl(monkeypatch)._auth_headers()
    assert h["Authorization"] == "Bearer tok" and h["x-goog-user-project"] == "proj-from-adc-file"


def test_google_nl_falls_back_to_env_project(monkeypatch):
    """gcloud ADC sets no quota project -> use GCP_PROJECT_ID; a missing header gives a 403 (seen 2026-09-21)."""
    _install_fake_google_auth(monkeypatch, quota_project_id=None)
    assert _nl(monkeypatch)._auth_headers()["x-goog-user-project"] == "proj-from-env"


def test_google_nl_classify_uses_headers(monkeypatch):
    _install_fake_google_auth(monkeypatch, quota_project_id="q")
    seen = {}

    def fake_post(url, *, headers, json, timeout):
        seen.update(headers=headers, body=json)
        return {"moderationCategories": [{"name": "Violence", "confidence": 0.9}, {"name": "Health", "confidence": 0.2}]}

    monkeypatch.setattr(providers, "_post", fake_post)
    r = _nl(monkeypatch).classify("The wolf ate grandma.", "en")
    assert seen["headers"]["x-goog-user-project"] == "q" and seen["body"]["document"]["language"] == "en"
    assert r.flagged and r.categories["Violence"] == 0.9
