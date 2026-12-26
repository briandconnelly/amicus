"""`scripts/check_codex_model_shapes.py` (#822): the two reasoning-level shapes amicus reads.

Every binary here is `tests/support/fake_codex_wire.py`; no real codex is run, and no real
models cache is read."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from amicus.backends.codex import contract as codex_contract
from amicus.backends.codex import models as codex_models

_SCRIPT = Path(__file__).parent.parent / "scripts" / "check_codex_model_shapes.py"
_spec = importlib.util.spec_from_file_location("check_codex_model_shapes", _SCRIPT)
assert _spec is not None and _spec.loader is not None
shapes = importlib.util.module_from_spec(_spec)
sys.modules["check_codex_model_shapes"] = shapes
_spec.loader.exec_module(shapes)

_FAKE = Path(__file__).parent / "support" / "fake_codex_wire.py"
VERSION = "0.180.0"


def _model(slug: str = "gpt-a") -> dict:
    """One entry as codex-cli 0.180.0 prints it, bundled or cached, cut to what is read."""
    return {
        "slug": slug,
        "default_reasoning_level": "low",
        "supported_reasoning_levels": [
            {"effort": "low", "description": "Fast"},
            {"effort": "high", "description": "Thorough"},
        ],
    }


def _catalog(*models: dict) -> dict:
    return {"models": list(models or (_model("gpt-a"), _model("gpt-b")))}


def _fake(root: Path, bundled: object = None, version: str = VERSION, **spec) -> Path:
    folder = root / "bin"
    folder.mkdir()
    exe = folder / "codex"
    shutil.copy(_FAKE, exe)
    exe.chmod(0o755)
    if bundled is not False:
        spec["bundled"] = _catalog()["models"] if bundled is None else bundled
    (folder / "codex.json").write_text(json.dumps({"version": version, **spec}))
    return exe


def _cache(root: Path, catalog: dict | None = None, client_version: str | None = VERSION) -> Path:
    path = root / "models_cache.json"
    body = {
        "fetched_at": "2026-12-26T20:36:25Z",
        "etag": "must-not-print",
        "identity": "must-not-print-either",
        **(catalog or _catalog()),
    }
    if client_version is not None:
        body["client_version"] = client_version
    path.write_text(json.dumps(body))
    return path


def _main(exe: Path, cache: Path) -> int:
    return shapes.main(["--bin", str(exe), "--cache", str(cache)])


def test_both_shapes_in_both_sources_is_observed(tmp_path, capsys):
    assert _main(_fake(tmp_path), _cache(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "bundled catalog: 2 models" in out
    assert "both shapes hold; written by client version 0.180.0" in out
    assert "OBSERVED: both shapes hold in the catalog served to 0.180.0" in out
    assert "must-not-print" not in out


def test_the_control_shape_is_what_amicus_parses():
    # Control for every case below: the fixture is read in full by the parser the check guards.
    listing = codex_models.parse_models(_catalog())
    assert listing is not None
    assert [m.default_reasoning_effort for m in listing.models] == ["low", "low"]
    assert [m.supported_reasoning_efforts for m in listing.models] == [("low", "high")] * 2
    assert shapes.shape_problems(_catalog()) == []


def _moved(field: str, value: object) -> dict:
    model = _model()
    model[field] = value
    return _catalog(model, _model("gpt-b"))


def _level(value: object) -> dict:
    model = _model()
    model["supported_reasoning_levels"][1] = value
    return _catalog(model, _model("gpt-b"))


@pytest.mark.parametrize(
    ("catalog", "said"),
    [
        (_moved("default_reasoning_level", None), "`default_reasoning_level` is not an effort"),
        (_moved("default_reasoning_level", {"effort": "low"}), "is not an effort string (dict)"),
        (_moved("default_reasoning_level", "not a token!"), "is not an effort string (str)"),
        (_moved("supported_reasoning_levels", None), "is not a list (null)"),
        (_moved("supported_reasoning_levels", {"low": {}}), "is not a list (dict)"),
        (_moved("supported_reasoning_levels", []), "`supported_reasoning_levels` is empty"),
        # The cases the tolerant parser hides: one good member keeps the list alive.
        (_level("high"), "`supported_reasoning_levels[1]` is not an object (str)"),
        (_level({"level": "high"}), "`supported_reasoning_levels[1].effort` is not an effort"),
        (_level({"effort": 3}), "`supported_reasoning_levels[1].effort` is not an effort"),
        (_moved("slug", 7), "entry 0: `slug` is not a slug amicus lists (int)"),
        ({"models": [_model(), "gpt-b"]}, "entry 1: not an object (str)"),
        ({"models": []}, "the catalog lists no models"),
    ],
)
@pytest.mark.parametrize("source", ["bundled", "cache"])
def test_a_moved_shape_fails_and_names_the_field(tmp_path, capsys, catalog, said, source):
    if source == "bundled":
        exe, cache = _fake(tmp_path, bundled=catalog["models"]), _cache(tmp_path)
    else:
        exe = _fake(tmp_path)
        cache = tmp_path / "models_cache.json"
        cache.write_text(json.dumps(catalog | {"client_version": VERSION}))
    assert _main(exe, cache) == 1
    out = capsys.readouterr().out
    assert said in out
    prefix = "FAIL bundled catalog: " if source == "bundled" else "FAIL models cache ("
    assert prefix in out
    assert "OBSERVED" not in out.replace("UNOBSERVED", "")


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"data": [], "client_version": VERSION}, "not an object with a `models` list"),
        ([_model()], "not an object with a `models` list (found list)"),
    ],
)
def test_a_cache_with_no_models_list_fails(tmp_path, capsys, body, said):
    # The fake always prints its bundled models inside a `models` list, so only a cache can
    # lack one.
    cache = tmp_path / "models_cache.json"
    cache.write_text(json.dumps(body))
    assert _main(_fake(tmp_path), cache) == 1
    assert f"FAIL models cache ({cache}): the catalog is {said}" in capsys.readouterr().out


def test_the_parser_hides_a_malformed_member_that_the_check_reports():
    # Why the check does not simply call the parser: this catalog parses without complaint.
    catalog = _level({"level": "high"})
    listing = codex_models.parse_models(copy.deepcopy(catalog))
    assert listing is not None
    assert listing.models[0].supported_reasoning_efforts == ("low",)
    assert shapes.shape_problems(catalog) != []


@pytest.mark.parametrize(
    ("client_version", "said"),
    [
        ("0.179.0", "was written by client version 0.179.0, not 0.180.0"),
        (None, "was written by client version unknown, not 0.180.0"),
    ],
)
def test_a_cache_another_version_wrote_is_not_an_observation(
    tmp_path, capsys, client_version, said
):
    exe = _fake(tmp_path)
    assert _main(exe, _cache(tmp_path, client_version=client_version)) == 3
    out = capsys.readouterr().out
    assert said in out
    assert "UNOBSERVED the served shape for 0.180.0" in out
    assert "both shapes hold; written by" in out


def test_a_moved_shape_in_another_versions_cache_still_fails(tmp_path, capsys):
    exe = _fake(tmp_path)
    cache = _cache(tmp_path, _moved("supported_reasoning_levels", None), client_version="0.179.0")
    assert _main(exe, cache) == 1
    assert "is not a list (null)" in capsys.readouterr().out


@pytest.mark.parametrize("content", [None, "not json", "x" * 10])
def test_a_missing_or_unreadable_cache_is_unobserved(tmp_path, capsys, content):
    cache = tmp_path / "models_cache.json"
    if content is not None:
        cache.write_text(content)
    assert _main(_fake(tmp_path), cache) == 3
    out = capsys.readouterr().out
    assert "is missing or could not be read" in out
    assert "bundled catalog: 2 models" in out


def test_an_oversized_catalog_is_reported(tmp_path, capsys):
    many = [_model(f"gpt-{n}") for n in range(codex_contract.MODELS_CACHE_MAX_ENTRIES + 1)]
    assert _main(_fake(tmp_path), _cache(tmp_path, {"models": many})) == 1
    assert "more than the 256 amicus reads" in capsys.readouterr().out


def test_too_many_levels_are_reported(tmp_path, capsys):
    model = _model()
    model["supported_reasoning_levels"] = [
        {"effort": f"e{n}"} for n in range(codex_contract.SUPPORTED_EFFORTS_MAX_ENTRIES + 1)
    ]
    assert _main(_fake(tmp_path), _cache(tmp_path, _catalog(model))) == 1
    assert "more than the 16 amicus reads" in capsys.readouterr().out


def test_a_repeated_effort_is_well_formed():
    model = _model()
    model["supported_reasoning_levels"] = [{"effort": "low"}, {"effort": "low"}]
    assert shapes.shape_problems(_catalog(model)) == []


def test_a_parser_that_reads_less_than_the_strict_check_accepted_is_reported(monkeypatch):
    # The two readings are held together: a parser change that starts dropping an entry or
    # its efforts fails here even though the catalog's shape did not move.
    monkeypatch.setattr(codex_models, "parse_models", lambda _raw: None)
    assert shapes.shape_problems(_catalog()) == [
        "amicus's parser did not read every entry the strict check accepted"
    ]
    monkeypatch.undo()
    real = codex_models.parse_models

    def no_efforts(raw):
        listing = real(raw)
        assert listing is not None
        first = listing.models[0]
        blank = type(first)(slug=first.slug)
        return type(listing)(models=(blank, *listing.models[1:]), source="cache")

    monkeypatch.setattr(codex_models, "parse_models", no_efforts)
    assert shapes.shape_problems(_catalog()) == [
        "gpt-a: amicus's parser read no efforts from an entry the strict check accepted"
    ]


def test_an_unreadable_binary_stops(tmp_path, capsys):
    exe = _fake(tmp_path, bundled=False)
    assert _main(exe, _cache(tmp_path)) == 2
    assert "STOPPED: `debug models --bundled` could not be read" in capsys.readouterr().out


def test_an_unreadable_version_stops(tmp_path, capsys):
    exe = _fake(tmp_path, version="not a release")
    assert _main(exe, _cache(tmp_path)) == 2
    assert "printed no release for --version" in capsys.readouterr().out


def test_the_default_cache_is_the_one_amicus_reads(tmp_path, capsys, monkeypatch):
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert shapes.default_cache() == home / codex_contract.MODELS_CACHE_FILENAME
    _cache(home)
    assert shapes.main(["--bin", str(_fake(tmp_path))]) == 0
    assert f"models cache ({home / 'models_cache.json'})" in capsys.readouterr().out


def test_no_resolvable_codex_home_is_unobserved(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(shapes, "default_cache", lambda: None)
    assert shapes.main(["--bin", str(_fake(tmp_path))]) == 3
    assert "no CODEX_HOME could be resolved" in capsys.readouterr().out


def test_the_fallback_listing_is_compared_and_never_fails(tmp_path, capsys, monkeypatch):
    exe, cache = _fake(tmp_path), _cache(tmp_path)
    monkeypatch.setattr(codex_contract, "KNOWN_MODEL_SLUGS", ("gpt-a", "gpt-b"))
    assert _main(exe, cache) == 0
    assert "fallback listing (KNOWN_MODEL_SLUGS): the same slugs" in capsys.readouterr().out
    monkeypatch.setattr(codex_contract, "KNOWN_MODEL_SLUGS", ("gpt-a", "gpt-gone"))
    assert _main(exe, cache) == 0
    out = capsys.readouterr().out
    assert "no longer served: gpt-gone; served and not listed: gpt-b" in out


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("client_version", "0.180.0 must-not-print"),
        ("client_version", "must-not-print 0.180.0"),
        ("client_version", "0.180.0\x1b[31m"),
        ("client_version", 180),
        ("fetched_at", "must-not-print"),
        ("fetched_at", "2026-12-26T20:36:25Z must-not-print"),
        ("fetched_at", "\x1b[31m2026-12-26"),
        ("fetched_at", ["2026-12-26T20:36:25Z"]),
    ],
)
def test_cache_metadata_is_printed_only_in_its_expected_form(tmp_path, capsys, field, value):
    cache = _cache(tmp_path)
    cache.write_text(json.dumps(json.loads(cache.read_text()) | {field: value}))
    code = _main(_fake(tmp_path), cache)
    out = capsys.readouterr().out
    assert "must-not-print" not in out and "\x1b" not in out
    if field == "client_version":
        # A value that only contains a release is not that release: nothing was observed.
        assert code == 3 and "written by client version unknown" in out
    else:
        assert code == 0 and "fetched unknown" in out


def test_well_formed_cache_metadata_is_printed(tmp_path, capsys):
    cache = _cache(tmp_path)
    body = json.loads(cache.read_text()) | {"fetched_at": "2026-12-26T20:36:25.988927Z"}
    cache.write_text(json.dumps(body))
    assert _main(_fake(tmp_path), cache) == 0
    out = capsys.readouterr().out
    assert "written by client version 0.180.0, fetched 2026-12-26T20:36:25.988927Z" in out
