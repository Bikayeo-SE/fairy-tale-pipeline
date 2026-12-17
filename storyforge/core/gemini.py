"""The single place that builds `google.genai.Client` — two authentication routes (D-029):

1. `GEMINI_API_KEY` (AI Studio) → Gemini Developer API.
2. No key → **Vertex AI** with Application Default Credentials (`gcloud auth
   application-default login`), project = `GCP_PROJECT_ID`, location `global`. Same models,
   same SDK; an organisation with `iam.disableServiceAccountKeyCreation` can still run it, and everything
   Google bills goes to one billing account.

Rubric, rewrite, translation, VLM (comply/llm.py) and image generation (produce/imagegen.py) all call
`make_client()`; `describe()` lets the log say which route is in use.
"""

from __future__ import annotations

from storyforge.core.config import ConfigError, load_settings

VERTEX_LOCATION = "global"


def backend() -> str:
    """'vertex' | 'developer'. GEMINI_BACKEND forces it; default: GCP_PROJECT_ID set → vertex, otherwise developer."""
    s = load_settings()
    if s.gemini_backend in ("vertex", "developer"):
        return s.gemini_backend
    return "vertex" if s.gcp_project_id else "developer"


def describe() -> str:
    s = load_settings()
    if backend() == "developer":
        return "Gemini Developer API (GEMINI_API_KEY)"
    return f"Vertex AI ({s.gcp_project_id or '?'}, {VERTEX_LOCATION}, ADC)"


def make_client():
    try:
        from google import genai
    except ImportError as e:
        raise ConfigError("google-genai is missing — pip install google-genai") from e
    s = load_settings()
    if backend() == "developer":
        s.require("gemini_api_key")
        return genai.Client(api_key=s.gemini_api_key)
    if not s.gcp_project_id:
        raise ConfigError("GEMINI_BACKEND=vertex but GCP_PROJECT_ID is missing from .env — docs/08-SETUP-KEYS.md section 2a.")
    s.require_google_credentials()  # ADC or a JSON file; a clear error if both are missing
    return genai.Client(vertexai=True, project=s.gcp_project_id, location=VERTEX_LOCATION)
