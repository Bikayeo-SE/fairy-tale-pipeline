"""Gemini for the rubric, rewriting and translation. A single entry point that returns JSON matching a schema.

API error -> `ProviderError` (fail closed). The rubric, rewriter and translate only know
`LLM.generate_json`, so tests swap in `FakeLLM` and need no network.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Protocol

from storyforge.comply.models import ProviderError
from storyforge.core.config import LLMCfg
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)


class LLM(Protocol):
    model: str

    def generate_json(
        self, prompt: str, schema: dict, temperature: float, images: tuple[Path, ...] = ()
    ) -> tuple[dict, str]:
        """Return (parsed json, actual model_version). `images` are sent along in order (for G1)."""
        ...


class GeminiLLM:
    def __init__(self, cfg: LLMCfg):
        self.cfg = cfg
        self.model = cfg.model
        from storyforge.core import gemini

        self._client = gemini.make_client()  # GEMINI_API_KEY or Vertex AI via ADC (D-029)
        from google import genai

        self._genai = genai
        log.info("Gemini LLM %s via %s", self.model, gemini.describe())

    def generate_json(
        self, prompt: str, schema: dict, temperature: float, images: tuple[Path, ...] = ()
    ) -> tuple[dict, str]:
        types = self._genai.types
        contents: list = [prompt]
        for p in images:
            contents.append(types.Part.from_bytes(data=p.read_bytes(), mime_type="image/png"))

        @api_retry(attempts=4, max_wait_s=20)
        def _go():
            return self._client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=temperature,
                    http_options=types.HttpOptions(timeout=int(self.cfg.timeout_s * 1000)),
                ),
            )

        try:
            resp = _go()
        except Exception as e:  # any SDK/network error after retries -> block
            raise ProviderError(f"gemini {self.model}: {e}") from e

        text = getattr(resp, "text", None)
        if not text:
            raise ProviderError(f"gemini {self.model}: empty response (blocked by safety filters?)")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ProviderError(f"gemini {self.model}: malformed JSON: {text[:200]}") from e
        version = getattr(resp, "model_version", None) or self.model
        return data, str(version)


class FakeLLM:
    """Used in tests: answers through the function `handler(prompt, schema, images) -> dict`."""

    model = "fake-llm"

    def __init__(self, handler):
        self.handler = handler
        self.calls: list[str] = []

    def generate_json(
        self, prompt: str, schema: dict, temperature: float, images: tuple[Path, ...] = ()
    ) -> tuple[dict, str]:
        self.calls.append(prompt)
        return self.handler(prompt, schema, images), self.model


def build_llm(cfg: LLMCfg) -> LLM:
    return GeminiLLM(cfg)
