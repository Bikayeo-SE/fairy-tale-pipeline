"""Gemini image generation port: a single `generate` function, with reference images attached as bytes.

Two kinds of failure are told apart because they are handled differently:
- `SafetyBlocked`: the model refuses because of content -> images.py escalates the prompt (docs/01-SPEC step 03)
- `ProviderError`: network error / corrupt response -> fail closed, stop the job

`FakeImageGen` is for tests: it returns a 3-colour PNG in the right palette and can be programmed to simulate a safety block.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageDraw

from storyforge.comply.models import ProviderError
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)


class SafetyBlocked(RuntimeError):
    """The model refused for content safety: escalate the prompt, do not retry blindly."""


@dataclass(frozen=True)
class GenRequest:
    model: str
    prompt: str
    refs: tuple[Path, ...]  # reference images (character sheet, style)
    aspect_ratio: str  # "9:16", "1:1"
    size: str  # "1K" | "2K"


class ImageGen(Protocol):
    def generate(self, req: GenRequest) -> bytes: ...


def _retryable(e: BaseException) -> bool:
    """On 429 (Vertex per-minute quota; measured 2026-09-21: gemini-3-pro-image ran dry after 3 images) and 5xx/timeout,
    wait and retry; other 4xx (prompt, permission, model) are real errors and retrying is pointless."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code is not None:
        return code == 429 or code >= 500
    return True  # timeout / network error without a code


class GeminiImageGen:
    def __init__(self, timeout_s: float):
        from storyforge.core import gemini

        self._client = gemini.make_client()  # GEMINI_API_KEY or Vertex AI through ADC (D-029)
        from google import genai

        self._genai = genai
        self.timeout_ms = int(timeout_s * 1000)
        log.info("Gemini image via %s", gemini.describe())

    def generate(self, req: GenRequest) -> bytes:
        types = self._genai.types
        parts = [req.prompt]
        for p in req.refs:
            parts.append(types.Part.from_bytes(data=p.read_bytes(), mime_type="image/png"))

        # per-minute 429: each wait is 20-120 s, 8 attempts (about 10 minutes at most) before giving up
        @api_retry(attempts=8, min_wait_s=20, max_wait_s=120, predicate=_retryable)
        def _go():
            return self._client.models.generate_content(
                model=req.model,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=req.aspect_ratio, image_size=req.size),
                    http_options=types.HttpOptions(timeout=self.timeout_ms),
                ),
            )

        try:
            resp = _go()
        except Exception as e:
            raise ProviderError(f"gemini image {req.model}: {e}") from e

        # blocked at the prompt level
        fb = getattr(resp, "prompt_feedback", None)
        if fb is not None and getattr(fb, "block_reason", None):
            raise SafetyBlocked(f"prompt blocked: {fb.block_reason}")

        cands = getattr(resp, "candidates", None) or []
        for c in cands:
            for part in (getattr(getattr(c, "content", None), "parts", None) or []):
                inline = getattr(part, "inline_data", None)
                if inline is not None and getattr(inline, "data", None):
                    return bytes(inline.data)
        reason = str(getattr(cands[0], "finish_reason", "")) if cands else "no-candidates"
        if any(k in reason.upper() for k in ("SAFETY", "PROHIBITED", "BLOCK")):
            raise SafetyBlocked(f"image blocked: {reason}")
        if "NO_IMAGE" in reason.upper():
            # The model answered with text instead of an image; seen 2026-09-21 when regenerating the big-bellied wolf scene after G1:
            # it is a silent refusal, so let the safety ladder change the prompt; it is not a provider error
            raise SafetyBlocked(f"the model returned no image ({reason}); treated as a refusal, escalating the safety ladder")
        raise ProviderError(f"gemini image {req.model}: no image in the response ({reason})")


class FakeImageGen:
    """Test double: a flat 3-colour PNG. `block_if(prompt) -> bool` simulates a safety block."""

    def __init__(self, paper="#F2EAD8", ink="#1A1A1A", spot="#A6462E", block_if=None, fail_if=None):
        self.colors = (paper, ink, spot)
        self.block_if = block_if
        self.fail_if = fail_if
        self.calls: list[GenRequest] = []

    def generate(self, req: GenRequest) -> bytes:
        self.calls.append(req)
        if self.fail_if and self.fail_if(req.prompt):
            raise ProviderError("fake error")
        if self.block_if and self.block_if(req.prompt):
            raise SafetyBlocked("fake block")
        w, h = {"9:16": (1080, 1920), "16:9": (1920, 1080)}.get(req.aspect_ratio, (1024, 1024))
        img = Image.new("RGB", (w, h), self.colors[0])
        d = ImageDraw.Draw(img)
        d.rectangle([w // 4, h // 4, 3 * w // 4, 3 * h // 4], fill=self.colors[2], outline=self.colors[1], width=12)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()


def png_bytes_to_file(data: bytes, path: Path) -> Path:
    """Write the bytes out as a real PNG (normalised through Pillow, since Gemini may return JPEG/WebP)."""
    img = Image.open(io.BytesIO(data)).convert("RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return path
