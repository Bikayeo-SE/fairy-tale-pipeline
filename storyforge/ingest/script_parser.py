"""Read the JSON script (schema in docs/01-SPEC.md step 01) and split it into sentences.

The sentence is the unit of the whole production chain: one TTS call, one WAV
file, one subtitle cue per sentence. Splitting happens here once, and every later step shares the result.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_serializer,
    field_validator,
    model_validator,
)

from storyforge.core import vocab
from storyforge.core.config import HEX_RE, ConfigError

Lang = Literal["vi", "en"]

# Sentence boundary: . ! ? … followed by whitespace. No split at a comma or
# semicolon; a "..." (three hand-typed dots) is a pause inside a sentence and does not split.
_SENTENCE_END = re.compile(r"(?<=[!?…])\s+|(?<!\.\.)(?<=\.)\s+")


def split_sentences(text: str) -> list[str]:
    """Split a passage into sentences, dropping extra whitespace and empty sentences."""
    text = " ".join(text.split())
    if not text:
        return []
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


class VoiceOverride(BaseModel):
    """The script overrides casting for one language: {"name": "vi-VN-Chirp3-HD-Puck", "rate": 0.95}."""

    model_config = ConfigDict(extra="forbid")

    name: str
    rate: float = Field(gt=0, default=1.0)


class CharacterProfile(BaseModel):
    """A character profile. A character that is to have spoken lines must have gender + age (for casting)."""

    model_config = ConfigDict(extra="forbid")

    name_vi: str | None = None
    name_en: str | None = None
    gender: str | None = None
    age: str | None = None
    personality: list[str] = []
    look: str | None = None
    voice: dict[str, VoiceOverride] | None = None  # lang -> override
    body: str = "humanoid"  # rig: humanoid | humanoid_robe (a skirt down to the ankles) | quadruped | bird (rig spec §2.1)
    # The three fields below are used only by the 3D path (stage) — `body` above stays the source of truth for the
    # 2D cutout rig and is left untouched so the old path keeps running exactly as before (task-10).
    archetype: str | None = None  # a CC0 archetype (vocab.ARCHETYPES); required when running --stage3d
    # material slot (per ArchetypeConfig.materials) -> an INDEX into the story's palette.colors — not
    # a hex code or a colour name, because PaletteDef is only a list of hex codes with no name keys (see
    # storyforge.stage.cast.resolve_cast).
    palette: dict[str, int] = {}
    accessories: list[str] = []  # accessory names (storyforge.stage.cast.ACCESSORY_SLOTS)

    @field_validator("body")
    @classmethod
    def _body(cls, v):
        return vocab.check_in("body", v, vocab.BODIES)

    @field_validator("archetype")
    @classmethod
    def _archetype(cls, v: str | None) -> str | None:
        if v is not None and v not in vocab.ARCHETYPES:
            raise ValueError(f"archetype {v!r} is not in vocab.ARCHETYPES")
        return v

    @field_validator("gender")
    @classmethod
    def _gender(cls, v):
        return None if v is None else vocab.check_in("gender", v, vocab.GENDERS)

    @field_validator("age")
    @classmethod
    def _age(cls, v):
        return None if v is None else vocab.check_in("age", v, vocab.AGES)

    @field_validator("personality")
    @classmethod
    def _personality(cls, v):
        return [vocab.check_in("personality", p, vocab.PERSONALITIES) for p in v]

    @property
    def can_speak(self) -> bool:
        return self.gender is not None and self.age is not None


class Line(BaseModel):
    """One line of speech — by the narrator or by a character."""

    model_config = ConfigDict(extra="forbid")

    speaker: str = vocab.NARRATOR
    vi: str
    en: str
    emotion: str = "neutral"

    @field_validator("emotion")
    @classmethod
    def _emotion(cls, v):
        return vocab.check_in("emotion", v, vocab.EMOTIONS)

    def text(self, lang: Lang) -> str:
        return getattr(self, lang)


_LINE_AT = re.compile(r"^line:(\d+)$")


class Action(BaseModel):
    """An action at a mark in the scene: `at` = seconds | "line:N" (the start of dialogue line N, 0-based) | "end"; `do` = a pose or a motion."""

    model_config = ConfigDict(extra="forbid")

    at: float | str
    do: str

    @field_validator("at")
    @classmethod
    def _at(cls, v):
        if isinstance(v, str):
            if v == "end" or _LINE_AT.match(v):
                return v
            raise ValueError(f"at must be seconds >= 0, 'line:N' or 'end', got {v!r}")
        if v < 0:
            raise ValueError(f"at must be >= 0, got {v}")
        return float(v)

    @field_validator("do")
    @classmethod
    def _do(cls, v):
        return vocab.check_in("do", v, vocab.POSES + vocab.MOTIONS)


class SceneChar(BaseModel):
    """A character in a scene: pose, position, motion (gems-cutout). A bare string = the id only."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pose: str = "standing"
    pos: str = "center"
    depth: str = "mid"
    motion: str | None = None
    facing: str | None = None
    x: float | None = None  # overrides the `pos` column: character centre / canvas width, 0-1
    actions: list[Action] = []

    @field_validator("x")
    @classmethod
    def _x(cls, v):
        if v is not None and not 0 <= v <= 1:
            raise ValueError(f"x must be in [0, 1], got {v}")
        return v

    @field_validator("pose")
    @classmethod
    def _pose(cls, v):
        return vocab.check_in("pose", v, vocab.POSES)

    @field_validator("pos")
    @classmethod
    def _pos(cls, v):
        return vocab.check_in("pos", v, vocab.POSITIONS)

    @field_validator("depth")
    @classmethod
    def _depth(cls, v):
        return vocab.check_in("depth", v, vocab.DEPTHS)

    @field_validator("motion")
    @classmethod
    def _motion(cls, v):
        return None if v is None else vocab.check_in("motion", v, vocab.MOTIONS)

    @field_validator("facing")
    @classmethod
    def _facing(cls, v):
        return None if v is None else vocab.check_in("facing", v, vocab.FACINGS)

    @property
    def is_bare(self) -> bool:
        """Every field other than id is the default -> in JSON only the id string is needed (the old form)."""
        return self == SceneChar(id=self.id)


@dataclass(frozen=True)
class SentenceUnit:
    """One split sentence with its speaker — the unit of TTS, the timeline, subtitles and mouth shapes."""

    text: str
    speaker: str
    line_idx: int  # 0-based within the scene
    emotion: str


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idx: int = Field(ge=1)
    # Old format: plain narration. Format with dialogue: `lines`, in which case vi/en are left empty.
    vi: str = ""
    en: str = ""
    image_prompt: str = ""  # textbook-2color
    background: str | None = None  # gems-cutout
    # JSON accepts a bare id string (the old form) or a SceneChar dict; inside the model it is always a SceneChar.
    chars: list[SceneChar] = []
    camera: str | None = None
    lines: list[Line] = []

    @field_validator("chars", mode="before")
    @classmethod
    def _chars(cls, v):
        if not isinstance(v, list):
            return v
        return [{"id": c} if isinstance(c, str) else c for c in v]

    @field_serializer("chars")
    def _dump_chars(self, chars: list[SceneChar]) -> list[str | dict]:
        """model_dump() returns exactly the shape that was read in: a bare string when every field is the default.
        That way script.gated.json and the human queue of an old script keep `["little-red"]` unchanged."""
        return [c.id if c.is_bare else c.model_dump() for c in chars]

    @field_validator("camera")
    @classmethod
    def _camera(cls, v):
        return None if v is None else vocab.check_in("camera", v, vocab.CAMERAS)

    @model_validator(mode="after")
    def _lines_xor_text(self):
        if self.lines and (self.vi or self.en):
            raise ValueError("a scene with `lines` must not set `vi`/`en` at the scene level")
        if not self.lines and not self.vi:
            # en may be empty: the rewriter builds a new scene from vi and translates it later
            raise ValueError("a scene must have `lines` or `vi`")
        return self

    @property
    def effective_lines(self) -> list[Line]:
        """Recomputed on every call: the rewriter assigns `scene.vi` directly, and that version must be the one that is seen."""
        if self.lines:
            if self.vi or self.en:
                # an old rewriter wrote vi/en onto a scene that has lines — we must not silently pick one side
                raise ConfigError(
                    f"scene {self.idx} has both `lines` and `vi`/`en` — safety net: the rewriter must write into `lines` (D-063)"
                )
            return self.lines
        return [Line(vi=self.vi, en=self.en)]

    @property
    def char_ids(self) -> list[str]:
        return [c.id for c in self.chars]

    @property
    def visual_prompt(self) -> str:
        """The picture description for G1/VLM: `image_prompt` (textbook) or `background` (gems-cutout)."""
        return self.image_prompt.strip() or (self.background or "").strip()

    @property
    def has_dialogue(self) -> bool:
        return any(line.speaker != vocab.NARRATOR for line in self.effective_lines)

    def text(self, lang: Lang) -> str:
        """The text for G0/rewriter. With dialogue -> each line carries a `[speaker]` label so the rubric knows who is speaking."""
        lines = self.effective_lines
        if not self.has_dialogue:
            return " ".join(line.text(lang) for line in lines)
        return "\n".join(f"[{line.speaker}] {line.text(lang)}" for line in lines)

    def units(self, lang: Lang) -> list[SentenceUnit]:
        out: list[SentenceUnit] = []
        for i, line in enumerate(self.effective_lines):
            for s in split_sentences(line.text(lang)):
                out.append(SentenceUnit(s, line.speaker, i, line.emotion))
        return out

    def sentences(self, lang: Lang) -> list[str]:
        return [u.text for u in self.units(lang)]


class PublishMeta(BaseModel):
    """Overrides the template in config/publish.yaml — every field is optional."""

    model_config = ConfigDict(extra="forbid")

    title_vi: str | None = None
    title_en: str | None = None
    description_vi: str | None = None
    description_en: str | None = None
    hashtags: list[str] | None = None


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")

    story_id: str
    # Defaults to being derived from story_id: "tam-cam-01" -> "tam-cam". Set it explicitly if different.
    tale_slug: str | None = None
    style_key: str
    spot_color: str
    palette_key: str | None = None  # gems-cutout (stage 2)
    target_age_tier: Literal["younger", "older"]
    # list[str] (old) or a dict id -> profile; normalised to a dict
    characters: list[str] | dict[str, CharacterProfile]
    scenes: list[Scene] = Field(min_length=1)
    publish: PublishMeta | None = None

    @field_validator("spot_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not HEX_RE.match(v):
            raise ValueError(f"spot_color must be of the form #RRGGBB, got {v!r}")
        return v.upper()

    @field_validator("characters")
    @classmethod
    def _profiles(cls, v):
        if isinstance(v, list):
            return {c: CharacterProfile() for c in v}
        return v

    @field_validator("scenes")
    @classmethod
    def _idx_contiguous(cls, scenes: list[Scene]) -> list[Scene]:
        got = [s.idx for s in scenes]
        want = list(range(1, len(scenes) + 1))
        if got != want:
            raise ValueError(f"scenes.idx must be 1..{len(scenes)} contiguous, got {got}")
        return scenes

    @model_validator(mode="after")
    def _refs_exist(self):
        for s in self.scenes:
            for cid in s.char_ids:
                if cid not in self.characters:
                    raise ValueError(f"scene {s.idx}: chars has {cid!r}, which is not declared in characters")
            for c in s.chars:
                body = self.characters[c.id].body
                try:
                    vocab.check_pose_for_body(c.pose, body)
                    if c.motion is not None:
                        vocab.check_motion_for_body(c.motion, body)
                    for a in c.actions:
                        if a.do in vocab.POSES:
                            vocab.check_pose_for_body(a.do, body)
                        else:
                            vocab.check_motion_for_body(a.do, body)
                        # 'line:N' must point at a line that really exists: catch it here (for free) rather than in motion.scene_specs
                        # — after the image generation + TTS has already been paid for.
                        if isinstance(a.at, str) and a.at != "end":
                            n_lines = len(s.effective_lines)
                            if int(a.at.split(":", 1)[1]) >= n_lines:
                                raise ValueError(f"actions.at {a.at!r} is out of range — line count in scene: {n_lines}")
                except ValueError as e:
                    raise ValueError(f"scene {s.idx}, character {c.id!r}: {e}") from None
            for line in s.lines:
                if line.speaker == vocab.NARRATOR:
                    continue
                prof = self.characters.get(line.speaker)
                if prof is None:
                    raise ValueError(f"scene {s.idx}: speaker {line.speaker!r} is not declared in characters")
                if not prof.can_speak:
                    raise ValueError(
                        f"scene {s.idx}: speaker {line.speaker!r} is missing gender/age in characters — needed for voice casting"
                    )
        return self

    def check_visuals(self) -> None:
        """The picture field required per style (spec step 01): `gems-cutout` -> every scene has a `background`;
        any other style -> every scene has a non-empty `image_prompt`.

        This is not in a model_validator because comply/rewriter builds new scenes with
        `Scene(vi=..., en="", image_prompt=ip_new or "", chars=[])` — no `background`, and
        `image_prompt` may be empty if the model returns it empty — and then calls `Script.model_validate` again; gate_script
        catches only ProviderError, so a hard validator would become an uncaught ValidationError AFTER the
        LLM has already been paid for. It is checked at the file-load boundary (`load_script`) and in the pipeline after G0, before images are generated.
        """
        if self.style_key == "gems-cutout":
            missing = [s.idx for s in self.scenes if not (s.background or "").strip()]
            if missing:
                raise ConfigError(
                    f"scenes {', '.join(map(str, missing))} are missing `background` — in the gems-cutout style every scene must have a background"
                )
            return
        missing = [s.idx for s in self.scenes if not s.image_prompt.strip()]
        if missing:
            raise ConfigError(
                f"scenes {', '.join(map(str, missing))} are missing `image_prompt` — in style {self.style_key!r} every scene must have an image_prompt"
            )

    @property
    def slug(self) -> str:
        if self.tale_slug:
            return self.tale_slug
        return re.sub(r"-\d+$", "", self.story_id)

    @property
    def chapter(self) -> str:
        """The episode number = the numeric suffix of story_id, kept as a string ("01") — the directory out/renders/<slug>/<chapter>/.
        With no numeric suffix (a regression case such as "tam-cam-raw") -> "01"."""
        m = re.search(r"-(\d+)$", self.story_id)
        return m.group(1) if m else "01"

    def sentence_units(self, lang: Lang) -> list[list[SentenceUnit]]:
        """Sentences with their speakers, per scene, in the same order as `scenes`."""
        out = [s.units(lang) for s in self.scenes]
        empty = [s.idx for s, ss in zip(self.scenes, out) if not ss]
        if empty:
            raise ConfigError(f"scenes {empty} have no sentence at lang={lang!r}")
        return out

    def sentences(self, lang: Lang) -> list[list[str]]:
        """Text only — for G0 and anywhere the speaker is not needed."""
        return [[u.text for u in units] for units in self.sentence_units(lang)]

    def speakers(self) -> list[str]:
        """Characters with spoken lines, in order of first appearance. The narrator is not included."""
        seen: list[str] = []
        for s in self.scenes:
            # iterate s.lines, not effective_lines: an old scene (vi/en) has only the narrator and never contributes a speaker
            for line in s.lines:
                if line.speaker != vocab.NARRATOR and line.speaker not in seen:
                    seen.append(line.speaker)
        return seen


def load_script(path: Path) -> Script:
    if not path.exists():
        raise ConfigError(f"Script not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}") from e
    try:
        script = Script.model_validate(data)
    except ValidationError as e:
        lines = [f"{path} has the wrong structure:"]
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"]) or "<root>"
            lines.append(f"  - {loc}: {err['msg']}")
        raise ConfigError("\n".join(lines)) from None
    try:
        script.check_visuals()
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None
    return script
