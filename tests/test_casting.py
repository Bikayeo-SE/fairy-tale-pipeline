"""Voice casting: deterministic, gender is a hard filter, no duplicates while the pool lasts, cast.json is stable across two episodes."""

import json

import pytest

from storyforge.core.config import ConfigError, load_voice
from storyforge.ingest.script_parser import Script
from storyforge.produce import casting


def _script(story_id="dialogue-01", chars=None, speakers=("wolf", "red")):
    chars = chars or {
        "red": {"gender": "female", "age": "child", "personality": ["cheerful"]},
        "wolf": {"gender": "male", "age": "adult", "personality": ["sly", "menacing"]},
        "granny": {"gender": "female", "age": "elder", "personality": ["gentle"]},
        "hunter": {"gender": "male", "age": "adult", "personality": ["calm"]},
        "bird": {"gender": "female", "age": "young", "personality": ["energetic"]},
        "fox": {"gender": "female", "age": "adult", "personality": ["sly"]},
    }
    lines = [{"speaker": s, "vi": f"{s} nói.", "en": f"{s} says."} for s in speakers]
    return Script.model_validate({
        "story_id": story_id, "style_key": "textbook-2color", "spot_color": "#2E5FA3",
        "target_age_tier": "younger", "characters": chars,
        "scenes": [{"idx": 1, "image_prompt": "p", "lines": lines}],
    })


def test_cast_is_deterministic_and_gender_hard(tmp_path):
    v = load_voice()
    a = casting.cast_story(_script(), "vi", v, tmp_path / "cast.json")
    b = casting.cast_story(_script(), "vi", v, tmp_path / "cast2.json")
    assert a == b
    pool = {p.name: p for p in v.pool("vi")}
    assert pool[a["wolf"].name].gender == "male" and pool[a["red"].name].gender == "female"
    assert a["wolf"].name != a["red"].name
    assert a["red"].language_code == "vi-VN"


def test_timbre_preference_and_rate():
    v = load_voice()
    red = _script().characters["red"]  # child + cheerful → light, rate 1 + 0.08 + 0.03
    assert casting.base_rate(red, v.casting) == pytest.approx(1.11)
    wolf = _script().characters["wolf"]  # adult sly menacing → 1 - 0.03 - 0.05
    assert casting.base_rate(wolf, v.casting) == pytest.approx(0.92)
    assert casting.line_rate(1.15, "scared", v.casting) == 1.2  # upper clamp
    assert casting.line_rate(0.85, "sad", v.casting) == 0.8  # lower clamp
    assert casting.line_rate(1.0, "neutral", v.casting) == 1.0


def test_pool_exhaustion_reuses_with_rate_offset(tmp_path):
    v = load_voice()
    fem = [p.name for p in v.pool("vi") if p.gender == "female"]
    # 4 female characters, the vi female pool has 3 voices -> the 4th character reuses one, with a rate offset
    sc = _script(speakers=("red", "granny", "bird", "fox"))
    cast = casting.cast_story(sc, "vi", v, tmp_path / "cast.json")
    names = [cast[s].name for s in ("red", "granny", "bird", "fox")]
    assert len(set(names[:3])) == 3 and set(names[:3]) <= set(fem)
    assert names[3] in names[:3]
    twin = next(s for s in ("red", "granny", "bird") if cast[s].name == names[3])
    assert cast["fox"].rate != cast[twin].rate


def test_cast_json_is_stable_across_chapters_and_adds_new(tmp_path):
    v = load_voice()
    p = tmp_path / "cast.json"
    first = casting.cast_story(_script("t-01", speakers=("wolf",)), "vi", v, p)
    second = casting.cast_story(_script("t-02", speakers=("red", "wolf")), "vi", v, p)
    assert second["wolf"] == first["wolf"]
    data = json.loads(p.read_text(encoding="utf-8"))
    assert set(data["vi"]) == {"wolf", "red"}
    # another language is written to the same file without removing vi
    casting.cast_story(_script("t-02", speakers=("red", "wolf")), "en", v, p)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert set(data) == {"vi", "en"} and data["en"]["wolf"]["language_code"] == "en-US"


def test_explicit_voice_override(tmp_path):
    v = load_voice()
    sc = _script(chars={"wolf": {"gender": "male", "age": "adult",
                                 "voice": {"vi": {"name": "vi-VN-Chirp3-HD-Puck", "rate": 0.95}}}},
                 speakers=("wolf",))
    cast = casting.cast_story(sc, "vi", v, tmp_path / "cast.json")
    assert cast["wolf"] == casting.VoiceChoice("vi-VN", "vi-VN-Chirp3-HD-Puck", 0.95)


def test_no_pool_for_gender_is_config_error(tmp_path):
    v = load_voice().model_copy(update={"cast_pool": {"vi": [p for p in load_voice().cast_pool["vi"] if p.gender == "male"]}})
    with pytest.raises(ConfigError, match="female"):
        casting.cast_story(_script(speakers=("red",)), "vi", v, tmp_path / "cast.json")


def test_narrator_choice():
    v = load_voice()
    n = casting.narrator_choice(v, "vi")
    assert n.name == v.voice("vi").name and n.rate == 1.0
