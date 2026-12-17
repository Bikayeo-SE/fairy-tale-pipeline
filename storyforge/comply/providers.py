"""External classifiers for G0 — each one is a key of the two-key scheme.

Any network error, timeout, 5xx, or unreadable response -> `ProviderError`. The caller
must treat that as BLOCK (rule 1). There is no path by which an API error becomes "pass".

HTTP calls go straight through httpx so no SDK is pulled in; wrapped in tenacity backoff + jitter.
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import ClassVar, Protocol

import httpx

from storyforge.comply.models import ProviderError, ProviderResult
from storyforge.core.config import ConfigError, ProviderCfg, load_settings
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)


class Provider(Protocol):
    name: str
    languages: list[str]

    def classify(self, text: str, lang: str) -> ProviderResult: ...


class ImageModerator(Protocol):
    name: str

    def classify_image(self, path: Path) -> ProviderResult: ...


class _Retryable(RuntimeError):
    pass


def _post(url: str, *, headers: dict, json: dict, timeout: float) -> dict:
    """POST with retries on transient errors (network, 429, 5xx). Any other 4xx is a configuration error -> no retry."""

    @api_retry(exceptions=(_Retryable,), attempts=4, max_wait_s=20)
    def _go() -> dict:
        try:
            r = httpx.post(url, headers=headers, json=json, timeout=timeout)
        except httpx.HTTPError as e:
            raise _Retryable(f"{url}: {e}") from e
        if r.status_code == 429 or r.status_code >= 500:
            raise _Retryable(f"{url}: HTTP {r.status_code} {r.text[:200]}")
        if r.status_code >= 400:
            raise ProviderError(f"{url}: HTTP {r.status_code} {r.text[:300]}")
        try:
            return r.json()
        except ValueError as e:
            raise ProviderError(f"{url}: response is not JSON") from e

    try:
        return _go()
    except _Retryable as e:
        raise ProviderError(str(e)) from e


class OpenAIModeration:
    name = "openai_moderation"

    def __init__(self, cfg: ProviderCfg):
        self.cfg = cfg
        self.languages = cfg.languages
        self.model = cfg.model or "omni-moderation-latest"
        load_settings().require("openai_api_key")

    def classify(self, text: str, lang: str) -> ProviderResult:
        data = _post(
            "https://api.openai.com/v1/moderations",
            headers={"Authorization": f"Bearer {load_settings().openai_api_key}"},
            json={"model": self.model, "input": text},
            timeout=self.cfg.timeout_s,
        )
        try:
            res = data["results"][0]
            return ProviderResult(
                provider=self.name,
                model_version=data.get("model", self.model),
                flagged=bool(res["flagged"]),
                categories={k: float(v) for k, v in res.get("category_scores", {}).items()},
                raw=data,
            )
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"openai moderation: response is missing field {e}") from e

    def classify_image(self, path: Path) -> ProviderResult:
        """Image input (G1): send a base64 data URL."""
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        data = _post(
            "https://api.openai.com/v1/moderations",
            headers={"Authorization": f"Bearer {load_settings().openai_api_key}"},
            json={
                "model": self.model,
                "input": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}],
            },
            timeout=self.cfg.timeout_s,
        )
        try:
            res = data["results"][0]
            return ProviderResult(
                provider=self.name,
                model_version=data.get("model", self.model),
                flagged=bool(res["flagged"]),
                categories={k: float(v) for k, v in res.get("category_scores", {}).items()},
                raw={"path": str(path)},
            )
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"openai moderation (image): response is missing field {e}") from e


class GoogleNLModerate:
    """Cloud Natural Language moderateText — English only. Uses a GCP service account."""

    name = "google_nl_moderate"
    # Labels worth blocking for children's content; confidence threshold
    FLAG_CATEGORIES: ClassVar[set[str]] = {
        "Death, Harm & Tragedy", "Violence", "Firearms & Weapons", "Toxic",
        "Derogatory", "Sexual", "Profanity", "Illicit Drugs", "War & Conflict",
    }
    FLAG_CONFIDENCE = 0.5

    def __init__(self, cfg: ProviderCfg):
        self.cfg = cfg
        self.languages = cfg.languages
        load_settings().require_google_credentials()

    def _auth_headers(self) -> dict[str, str]:
        """Bearer token + `x-goog-user-project`: a user's ADC (gcloud) carries no quota project, and
        the REST endpoint language.googleapis.com answers 403 without one (seen 2026-09-21 on the en version). The client library
        (TTS) reads quota_project_id from the ADC file by itself; a hand-made REST call has to attach it."""
        try:
            import google.auth
            import google.auth.transport.requests
        except ImportError as e:
            raise ConfigError("google-auth is missing") from e
        creds, project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(google.auth.transport.requests.Request())
        quota = getattr(creds, "quota_project_id", None) or load_settings().gcp_project_id or project
        headers = {"Authorization": f"Bearer {creds.token}"}
        if quota:
            headers["x-goog-user-project"] = quota
        return headers

    def classify(self, text: str, lang: str) -> ProviderResult:
        data = _post(
            "https://language.googleapis.com/v1/documents:moderateText",
            headers=self._auth_headers(),
            json={"document": {"type": "PLAIN_TEXT", "language": lang, "content": text}},
            timeout=self.cfg.timeout_s,
        )
        cats = {c.get("name", "?"): float(c.get("confidence", 0)) for c in data.get("moderationCategories", [])}
        flagged = any(
            v >= self.FLAG_CONFIDENCE for k, v in cats.items() if k in self.FLAG_CATEGORIES
        )
        return ProviderResult(self.name, "moderateText-v1", flagged, cats, data)


class AzureContentSafety:
    name = "azure_content_safety"

    def __init__(self, cfg: ProviderCfg, severity_block: int):
        self.cfg = cfg
        self.languages = cfg.languages
        self.severity_block = severity_block
        load_settings().require("azure_content_safety_endpoint", "azure_content_safety_key")

    def classify(self, text: str, lang: str) -> ProviderResult:
        s = load_settings()
        ver = self.cfg.api_version or "2024-09-01"
        data = _post(
            f"{s.azure_content_safety_endpoint.rstrip('/')}/contentsafety/text:analyze?api-version={ver}",
            headers={"Ocp-Apim-Subscription-Key": s.azure_content_safety_key},
            json={
                "text": text,
                "categories": ["Hate", "SelfHarm", "Sexual", "Violence"],
                "outputType": "EightSeverityLevels",
            },
            timeout=self.cfg.timeout_s,
        )
        cats = {c.get("category", "?"): float(c.get("severity", 0)) for c in data.get("categoriesAnalysis", [])}
        flagged = any(v >= self.severity_block for v in cats.values())
        return ProviderResult(self.name, f"text:analyze@{ver}", flagged, cats, data)


def build_providers(providers_cfg: dict[str, ProviderCfg], azure_severity_block: int) -> list[Provider]:
    """Build the enabled providers. A missing key -> ConfigError naming the specific variable."""
    out: list[Provider] = []
    for name, cfg in providers_cfg.items():
        if not cfg.enabled:
            continue
        if name == "openai_moderation":
            out.append(OpenAIModeration(cfg))
        elif name == "google_nl_moderate":
            out.append(GoogleNLModerate(cfg))
        elif name == "azure_content_safety":
            out.append(AzureContentSafety(cfg, azure_severity_block))
        else:
            raise ConfigError(f"comply.yaml: unknown provider {name!r}")
    return out
