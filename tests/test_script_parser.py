import json
from pathlib import Path

import pytest

from storyforge.core.config import ConfigError
from storyforge.ingest.script_parser import Script, load_script, split_sentences

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_LINES = ROOT / "tests" / "fixtures" / "lines-script.json"


def test_split_sentences_basic():
    assert split_sentences("Một. Hai! Ba? Bốn…") == ["Một.", "Hai!", "Ba?", "Bốn…"]


def test_split_sentences_keeps_commas_and_ellipsis_inside():
    s = "Bà ơi, sao tai bà to thế... em hỏi. Xong."
    assert split_sentences(s) == ["Bà ơi, sao tai bà to thế... em hỏi.", "Xong."]


def test_split_sentences_collapses_whitespace():
    assert split_sentences("  A.\n\n  B.  ") == ["A.", "B."]


def test_example_script_loads_and_has_diacritic_test_string():
    sc = load_script(ROOT / "examples" / "little-red-riding-hood.json")
    assert len(sc.scenes) == 8
    assert sc.slug == "little-red-riding-hood"
    assert any("nghiêng ngả tựa hồ" in s.vi for s in sc.scenes)
    assert all(sc.sentences("vi")) and all(sc.sentences("en"))


def test_bad_idx_rejected(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(
        '{"story_id":"x-01","style_key":"s","spot_color":"#000000",'
        '"target_age_tier":"younger","characters":[],'
        '"scenes":[{"idx":2,"vi":"a.","en":"b.","image_prompt":"p"}]}',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="idx"):
        load_script(p)


def _write(tmp_path, data):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _lines_script():
    return {
        "story_id": "dialogue-01",
        "style_key": "textbook-2color",
        "spot_color": "#2E5FA3",
        "target_age_tier": "younger",
        "characters": {
            "red": {"name_vi": "Cô bé", "name_en": "Little Red", "gender": "female", "age": "child",
                    "personality": ["cheerful"], "look": "a girl in a red hooded scarf"},
            "wolf": {"gender": "male", "age": "adult", "personality": ["sly", "menacing"]},
            "tree": {},
        },
        "scenes": [
            {"idx": 1, "vi": "Ngày xưa có một cô bé. Em rất ngoan.", "en": "Once. Twice.",
             "image_prompt": "p", "chars": ["red"]},
            {"idx": 2, "image_prompt": "p",
             "chars": [{"id": "red", "pos": "left"}, {"id": "wolf", "pose": "leaning", "pos": "right", "motion": "enter_right"}],
             "camera": "push_in",
             "lines": [
                 {"speaker": "narrator", "vi": "Sói cất tiếng hỏi:", "en": "The wolf asked:"},
                 {"speaker": "wolf", "vi": "Cháu đi đâu đấy? Nói đi!", "en": "Where are you going? Tell me!", "emotion": "sly"},
                 {"speaker": "red", "vi": "Cháu đi thăm bà.", "en": "To see grandma."},
             ]},
        ],
    }


def test_old_scene_is_one_narrator_line_and_plain_text(tmp_path):
    sc = load_script(_write(tmp_path, _lines_script()))
    s1 = sc.scenes[0]
    assert [line.speaker for line in s1.effective_lines] == ["narrator"]
    assert s1.text("vi") == "Ngày xưa có một cô bé. Em rất ngoan."  # no label when there is only the narrator
    assert s1.sentences("vi") == ["Ngày xưa có một cô bé.", "Em rất ngoan."]
    assert s1.char_ids == ["red"]


def test_old_scene_lines_follow_vi_mutation(tmp_path):
    # the rewriter assigns s.vi directly; effective_lines must reflect it immediately and not keep the old version
    sc = load_script(_write(tmp_path, _lines_script()))
    s1 = sc.scenes[0]
    s1.vi = "Đã viết lại."
    assert s1.text("vi") == "Đã viết lại."


def test_dialogue_scene_units_and_tagged_text(tmp_path):
    sc = load_script(_write(tmp_path, _lines_script()))
    s2 = sc.scenes[1]
    assert s2.text("vi") == "[narrator] Sói cất tiếng hỏi:\n[wolf] Cháu đi đâu đấy? Nói đi!\n[red] Cháu đi thăm bà."
    units = s2.units("vi")
    assert [(u.text, u.speaker, u.line_idx, u.emotion) for u in units] == [
        ("Sói cất tiếng hỏi:", "narrator", 0, "neutral"),
        ("Cháu đi đâu đấy?", "wolf", 1, "sly"),
        ("Nói đi!", "wolf", 1, "sly"),
        ("Cháu đi thăm bà.", "red", 2, "neutral"),
    ]
    assert s2.char_ids == ["red", "wolf"]
    assert s2.chars[1].pose == "leaning" and s2.chars[0].pose == "standing"
    assert sc.sentences("vi")[1] == [u.text for u in units]
    assert sc.speakers() == ["wolf", "red"]


def test_characters_list_normalises_to_profiles(tmp_path):
    d = _lines_script()
    d["characters"] = ["red"]
    d["scenes"] = d["scenes"][:1]
    sc = load_script(_write(tmp_path, d))
    assert list(sc.characters) == ["red"] and sc.characters["red"].gender is None
    assert sc.speakers() == []


def test_speaker_without_profile_rejected(tmp_path):
    d = _lines_script()
    d["scenes"][1]["lines"][1]["speaker"] = "tree"  # it is in characters but has no gender/age
    with pytest.raises(ConfigError, match="tree"):
        load_script(_write(tmp_path, d))


def test_unknown_speaker_and_char_rejected(tmp_path):
    d = _lines_script()
    d["scenes"][1]["lines"][1]["speaker"] = "ghost"
    with pytest.raises(ConfigError, match="ghost"):
        load_script(_write(tmp_path, d))
    d = _lines_script()
    d["scenes"][1]["chars"].append({"id": "ghost"})
    with pytest.raises(ConfigError, match="ghost"):
        load_script(_write(tmp_path, d))


def test_vocab_enforced(tmp_path):
    d = _lines_script()
    d["scenes"][1]["chars"][1]["pose"] = "flying"
    with pytest.raises(ConfigError, match="pose"):
        load_script(_write(tmp_path, d))
    d = _lines_script()
    d["scenes"][1]["lines"][1]["emotion"] = "ecstatic"
    with pytest.raises(ConfigError, match="emotion"):
        load_script(_write(tmp_path, d))
    d = _lines_script()
    d["characters"]["wolf"]["age"] = "ancient"
    with pytest.raises(ConfigError, match="age"):
        load_script(_write(tmp_path, d))


def test_scene_with_both_lines_and_vi_rejected(tmp_path):
    d = _lines_script()
    d["scenes"][1]["vi"] = "x."
    with pytest.raises(ConfigError, match="lines"):
        load_script(_write(tmp_path, d))


# ---------------------------------------------------------------- C1: model_dump keeps the shape of chars


def test_model_dump_of_old_script_keeps_bare_char_ids_and_roundtrips():
    """script.gated.json / the human queue write model_dump(): an old script must come out as list[str] as before
    (db.sync_from_jsonl puts it into TEXT[]), and loading it again must give back the same model."""
    path = ROOT / "examples" / "little-red-riding-hood.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    sc = load_script(path)
    dumped = sc.model_dump()
    for raw_scene, scene in zip(raw["scenes"], dumped["scenes"]):
        assert scene["chars"] == raw_scene.get("chars", [])
        assert all(isinstance(c, str) for c in scene["chars"])
    assert Script.model_validate(dumped) == sc
    assert json.loads(json.dumps(dumped, ensure_ascii=False)) == dumped  # it can be JSON-serialised


def test_model_dump_keeps_dict_chars_when_fields_not_default(tmp_path):
    d = json.loads(FIXTURE_LINES.read_text(encoding="utf-8"))
    d["scenes"][1]["chars"] = ["little-red", {"id": "wolf", "pose": "leaning", "pos": "right", "motion": "enter_right"}]
    sc = load_script(_write(tmp_path, d))
    dumped = sc.model_dump()
    assert dumped["scenes"][0]["chars"] == ["little-red"]  # default -> bare string
    assert dumped["scenes"][1]["chars"][0] == "little-red"
    wolf_char = dumped["scenes"][1]["chars"][1]
    assert isinstance(wolf_char, dict) and (wolf_char["id"], wolf_char["pose"], wolf_char["pos"], wolf_char["motion"]) == ("wolf", "leaning", "right", "enter_right")
    assert Script.model_validate(dumped) == sc
    # the original fixture (chars all bare strings) also round-trips
    sc0 = load_script(FIXTURE_LINES)
    assert Script.model_validate(sc0.model_dump()) == sc0
    assert all(isinstance(c, str) for s in sc0.model_dump()["scenes"] for c in s["chars"])


# ---------------------------------------------------------------- I4(b): the picture field required per style


def test_textbook_scene_without_image_prompt_rejected_at_load(tmp_path):
    d = _lines_script()
    d["scenes"][1].pop("image_prompt")
    with pytest.raises(ConfigError, match=r"scenes 2.*image_prompt"):
        load_script(_write(tmp_path, d))
    d = _lines_script()
    d["scenes"][0]["image_prompt"] = "   "
    with pytest.raises(ConfigError, match=r"scenes 1.*image_prompt"):
        load_script(_write(tmp_path, d))


def test_gems_cutout_scene_needs_background_not_image_prompt(tmp_path):
    d = _lines_script()
    d["style_key"] = "gems-cutout"
    for s in d["scenes"]:
        s.pop("image_prompt")
        s["background"] = "bright-forest"
    assert load_script(_write(tmp_path, d)).scenes[1].background == "bright-forest"
    d["scenes"][1].pop("background")
    with pytest.raises(ConfigError, match=r"scenes 2.*background"):
        load_script(_write(tmp_path, d))


def test_all_bundled_scripts_still_load():
    for p in [*(ROOT / "examples").glob("*.json"), *(ROOT / "tests" / "regression" / "cases").glob("*.json")]:
        if p.name.endswith(".expect.json"):
            continue
        load_script(p)


def test_scene_without_lines_needs_vi(tmp_path):
    # the rewriter builds Scene(vi=..., en="") and only then translates -> en may be empty, vi may not
    d = _lines_script()
    d["scenes"][0].pop("vi")
    with pytest.raises(ConfigError, match="vi"):
        load_script(_write(tmp_path, d))
    d = _lines_script()
    d["scenes"][0]["en"] = ""
    assert load_script(_write(tmp_path, d)).scenes[0].text("en") == ""


def test_scene_visual_prompt_prefers_image_prompt_then_background(tmp_path):
    d = _lines_script()
    d["scenes"][0]["image_prompt"] = "a girl on a forest path"
    sc = load_script(_write(tmp_path, d))
    assert sc.scenes[0].visual_prompt == "a girl on a forest path"
    d = _lines_script()
    d["style_key"] = "gems-cutout"
    d["palette_key"] = "warm-ochre"
    for s in d["scenes"]:
        s.pop("image_prompt", None)
        s["background"] = "a sparse forest in early morning"
    sc = load_script(_write(tmp_path, d))
    assert sc.scenes[1].visual_prompt == "a sparse forest in early morning"


# ---------------------------------------------------------------- Task 2: the real gems script


def test_gems_example_script_is_complete_and_matches_tale():
    from storyforge.core.config import load_style, load_tale
    from storyforge.produce.gems_assets import needed_chars

    sc = load_script(Path("examples/little-red-riding-hood-gems.json"))
    tale = load_tale(sc.slug)
    assert sc.slug == "little-red-riding-hood" and sc.chapter == "01" and sc.style_key == "gems-cutout"
    assert sc.spot_color == load_style().spot(tale.spot_color_key).hex
    assert set(sc.characters) == set(tale.characters)
    assert all(p.can_speak and p.look for p in sc.characters.values())
    assert len(sc.scenes) == 8 and all(s.background for s in sc.scenes)
    assert sc.speakers() == ["little-red", "wolf", "hunter", "grandma"]
    assert needed_chars(sc) == ["little-red", "wolf", "hunter", "grandma"]
    for lang in ("vi", "en"):
        units = sc.sentence_units(lang)
        assert all(units)
    text = " ".join(s.text("vi") for s in sc.scenes)
    for bad in ("rạch", "dao", "nhồi đá", "ăn thịt"):
        assert bad not in text
    assert "không bao giờ trở lại" in text and "người lạ" in text


# ---------------------------------------------------------------- rig: body, actions, motion per body


def _gems_base(**chars):
    base = {
        "story_id": "t-01", "style_key": "gems-cutout", "palette_key": "warm-ochre", "spot_color": "#A6462E",
        "target_age_tier": "younger",
        "characters": {"a": {"gender": "female", "age": "child", **chars.get("a", {})}, "b": {"gender": "male", "age": "adult", **chars.get("b", {})}},
        "scenes": [{"idx": 1, "background": "x", "chars": [{"id": "a"}], "vi": "Một.", "en": "One."}],
    }
    return base


def test_body_defaults_humanoid_and_validates():
    from storyforge.ingest.script_parser import Script

    s = Script.model_validate(_gems_base())
    assert s.characters["a"].body == "humanoid"
    s = Script.model_validate(_gems_base(b={"body": "quadruped"}))
    assert s.characters["b"].body == "quadruped"
    with pytest.raises(ValueError, match="body"):
        Script.model_validate(_gems_base(b={"body": "fish"}))


def test_pose_and_motion_checked_against_body():
    from storyforge.ingest.script_parser import Script

    d = _gems_base(b={"body": "bird"})
    d["scenes"][0]["chars"] = [{"id": "b", "pose": "flying", "motion": "fly_in_left"}]
    Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "b", "pose": "walking"}]
    with pytest.raises(ValueError, match="pose"):
        Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "a", "pose": "flying"}]
    with pytest.raises(ValueError, match="pose"):
        Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "a", "motion": "fly_in_left"}]
    with pytest.raises(ValueError, match="motion"):
        Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "b", "motion": "walk_to_center"}]
    with pytest.raises(ValueError, match="motion"):
        Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "b", "motion": "enter_left"}]  # the old name is valid for every body
    Script.model_validate(d)


def test_humanoid_robe_walks_but_does_not_fly():
    """A long skirt is still a walking person: 7 poses like humanoid, `walk_*` is valid, `fly_*` is not (D-040)."""
    from storyforge.core import vocab
    from storyforge.ingest.script_parser import Script

    d = _gems_base(b={"body": "humanoid_robe"})
    assert Script.model_validate(d).characters["b"].body == "humanoid_robe"
    assert vocab.POSES_BY_BODY["humanoid_robe"] == vocab.POSES_BY_BODY["humanoid"]
    d["scenes"][0]["chars"] = [{"id": "b", "pose": "sitting", "motion": "walk_in_left"}]
    Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "b", "motion": "fly_in_left"}]
    with pytest.raises(ValueError, match="motion"):
        Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "b", "pose": "flying"}]
    with pytest.raises(ValueError, match="pose"):
        Script.model_validate(d)
    assert vocab.resolve_motion("enter_left", "humanoid_robe") == "walk_in_left"


def test_actions_and_x_parse_and_validate():
    from storyforge.ingest.script_parser import Script

    d = _gems_base()
    d["scenes"][0]["chars"] = [{"id": "a", "x": 0.3, "actions": [{"at": "line:0", "do": "pointing"}, {"at": 1.5, "do": "walk_to_right"}, {"at": "end", "do": "sitting"}]}]
    s = Script.model_validate(d)
    c = s.scenes[0].chars[0]
    assert c.x == 0.3 and [a.do for a in c.actions] == ["pointing", "walk_to_right", "sitting"] and c.actions[0].at == "line:0"
    assert not c.is_bare
    for bad in ({"at": "line:x", "do": "pointing"}, {"at": -1, "do": "pointing"}, {"at": 0, "do": "dance"}, {"at": "soon", "do": "pointing"}):
        d["scenes"][0]["chars"] = [{"id": "a", "actions": [bad]}]
        with pytest.raises(ValueError):
            Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "a", "x": 1.2}]
    with pytest.raises(ValueError, match="x"):
        Script.model_validate(d)


def test_resolve_motion_legacy_aliases():
    from storyforge.core import vocab

    assert vocab.resolve_motion("enter_left", "humanoid") == "walk_in_left"
    assert vocab.resolve_motion("exit_right", "quadruped") == "walk_out_right"
    assert vocab.resolve_motion("enter_right", "bird") == "fly_in_right"
    assert vocab.resolve_motion("shake", "bird") == "shake"


def test_action_line_index_must_exist_in_scene():
    """actions.at 'line:N' with N >= the scene's line count must fail IMMEDIATELY on load — before any step that costs money,
    without waiting for scene_specs (after the images + TTS have been generated)."""
    from storyforge.ingest.script_parser import Script

    d = _gems_base()
    d["scenes"][0]["chars"] = [{"id": "a", "actions": [{"at": "line:0", "do": "pointing"}]}]
    Script.model_validate(d)  # a vi/en scene = 1 line -> line:0 is valid
    d["scenes"][0]["chars"] = [{"id": "a", "actions": [{"at": "line:1", "do": "pointing"}]}]
    with pytest.raises(ValueError, match=r"scene 1, character 'a': actions.at 'line:1' is out of range — line count in scene: 1"):
        Script.model_validate(d)
    d["scenes"][0].pop("vi"), d["scenes"][0].pop("en")
    d["scenes"][0]["lines"] = [{"vi": "Một.", "en": "One."}, {"speaker": "a", "vi": "Hai.", "en": "Two."}, {"vi": "Ba.", "en": "Three."}]
    d["scenes"][0]["chars"] = [{"id": "a", "actions": [{"at": "line:2", "do": "pointing"}]}]
    Script.model_validate(d)
    d["scenes"][0]["chars"] = [{"id": "a", "actions": [{"at": "line:3", "do": "pointing"}]}]
    with pytest.raises(ValueError, match="line count in scene: 3"):
        Script.model_validate(d)
