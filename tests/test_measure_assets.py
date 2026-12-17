"""measure_assets measures with exactly the asset_check functions, on stub assets (rig, Task 13)."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from storyforge.core.config import load_images, load_style, load_tale
from storyforge.ingest.script_parser import load_script
from storyforge.produce import gems_assets
from storyforge.produce.stubs import FakeGemsGen, StubVision

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import measure_assets

FIX = Path("tests/fixtures/gems-script.json")


def _build_stub_assets(tmp_path, flat_bg_for=frozenset()):
    """Stub backgrounds + rig + mouths into tmp/scenes, tmp/chars (like pipeline --stub-images)."""
    style = load_style()
    gems = style.gems("gems-cutout")
    script = load_script(FIX)
    palette = gems.palette(script.palette_key)
    tale = load_tale(script.slug)
    cfg = load_images()
    gen = FakeGemsGen(palette, flat_bg_for=flat_bg_for)
    vision = StubVision()
    st = style.for_format("vertical")
    scenes_root, chars_root = tmp_path / "scenes", tmp_path / "chars"
    gems_assets.build_backgrounds(script, gems, palette, st, cfg, gen, scenes_root, tmp_path / "q")
    gems_assets.build_rigs(script, tale, {}, gems, palette, cfg, gen, vision, chars_root, tmp_path / "q")
    gems_assets.build_mouths(script, tale, {}, gems, palette, cfg, gen, chars_root, tmp_path / "q")
    return script, gems, scenes_root, chars_root


def test_measure_reports_every_asset_and_thresholds(tmp_path):
    script, gems, scenes_root, chars_root = _build_stub_assets(tmp_path, flat_bg_for={2})

    rep = measure_assets.measure(script.story_id, script.slug, "vertical", scenes_root, chars_root, gems)
    assert [b["idx"] for b in rep["backgrounds"]] == [1, 2, 3]
    assert rep["backgrounds"][1]["ok"] is False and "flat background" in rep["backgrounds"][1]["reasons"][0]
    assert rep["backgrounds"][0]["ok"] is True and rep["backgrounds"][0]["local_std"] > gems.asset_check.bg_min_local_std
    assert {x["char"] for x in rep["rigs"]} == set(gems_assets.needed_chars(script))
    assert all(p["ok"] for p in rep["rigs"]) and all(0 < p["coverage"] < 1 for p in rep["rigs"])
    assert set(rep["mouths"][0]["cells"]) == set("ABCDEF") and all(m["ok"] for m in rep["mouths"])
    assert rep["thresholds"]["bg_min_local_std"] == gems.asset_check.bg_min_local_std


def test_measure_reads_keyed_mouth_files_like_the_gate(tmp_path):
    """I4(a): by default it measures `mouth_<k>.png` on disk (exactly what gate_assets reads), without re-keying from raw;
    a missing cell -> that character's mouth FAILS, with the file name in the reason. A rig missing its keyed file is reported as FAIL, not skipped."""
    script, gems, scenes_root, chars_root = _build_stub_assets(tmp_path)
    cdir = chars_root / script.slug / "little-red"
    (cdir / "mouth_A.png").unlink()
    (cdir / "rig.png").unlink()
    rep = measure_assets.measure(script.story_id, script.slug, "vertical", scenes_root, chars_root, gems)
    m = next(x for x in rep["mouths"] if x["char"] == "little-red")
    assert m["ok"] is False and any("mouth_A.png" in r for r in m["reasons"])
    assert all(x["ok"] for x in rep["mouths"] if x["char"] != "little-red")
    p = next(x for x in rep["rigs"] if x["char"] == "little-red")
    assert p["ok"] is False and p["reasons"] == ["missing rig.png/rig.json; run --rekey or render again"]
    assert {x["char"] for x in rep["rigs"]} == set(gems_assets.needed_chars(script))


def test_rekey_rewrites_keyed_files_from_raw_and_reports_ok(tmp_path, capsys, monkeypatch):
    """I4(b): --rekey re-keys in place from .raw.png with the current keying (no API), then measures:
    mouth_A.png is rewritten (mtime increases), the missing rig.png is recreated, the report is OK."""
    script, gems, _scenes_root, chars_root = _build_stub_assets(tmp_path)
    cdir = chars_root / script.slug / "little-red"
    mouth_a, rig_png = cdir / "mouth_A.png", cdir / "rig.png"
    rig_png.unlink()
    old = mouth_a.stat().st_mtime_ns - 10_000_000_000
    os.utime(mouth_a, ns=(old, old))
    keying = gems.keying.model_copy(update={"sat_min": 0.35})
    gems2 = gems.model_copy(update={"keying": keying})
    monkeypatch.setattr(measure_assets, "load_style", lambda: SimpleNamespace(gems=lambda key: gems2))
    rc = measure_assets.main([script.story_id, "--fmt", "vertical", "--assets-root", str(tmp_path), "--rekey", "--json", str(tmp_path / "m.json")])
    assert rc == 0
    assert mouth_a.stat().st_mtime_ns > old and rig_png.exists()
    rep = json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))
    assert rep["rekeyed"] > 0
    assert all(m["ok"] for m in rep["mouths"]) and all(p["ok"] for p in rep["rigs"])
    assert {x["char"] for x in rep["rigs"]} == set(gems_assets.needed_chars(script))
    assert "re-keyed" in capsys.readouterr().out


def test_missing_assets_dir_returns_1(tmp_path, capsys):
    """I4(c): not rendered yet -> no assets/chars/<slug> -> prints a message, exit code 1 (no traceback)."""
    rc = measure_assets.main(["little-red-riding-hood-97", "--assets-root", str(tmp_path)])
    assert rc == 1
    assert "not rendered yet" in capsys.readouterr().out


def test_cli_prints_table_and_writes_json(tmp_path, capsys, monkeypatch):
    # reuse the previous test's assets through a fake measure() so nothing is regenerated
    (tmp_path / "chars" / "little-red-riding-hood").mkdir(parents=True)
    fake = {"backgrounds": [{"idx": 1, "local_std": 9.5, "ok": True, "reasons": []}], "rigs": [], "mouths": [], "thresholds": {"bg_min_local_std": 6.0}}
    monkeypatch.setattr(measure_assets, "measure", lambda *a, **k: fake)
    rc = measure_assets.main(["little-red-riding-hood-97", "--fmt", "vertical", "--assets-root", str(tmp_path), "--json", str(tmp_path / "m.json")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "bg_01" in out and "9.5" in out and "OK" in out
    assert json.loads((tmp_path / "m.json").read_text(encoding="utf-8")) == fake
