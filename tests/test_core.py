"""Unit tests for shared helpers, presets, design resolution and text formatting."""

from __future__ import annotations

from pathlib import Path

import pytest

from rea_book import i18n, presets, textfmt
from rea_book.design import (
    DEFAULT_OPTIONS,
    default_design,
    describe_theme,
    document_direction,
    document_language,
    resolve_workspace_theme,
    source_design_summary,
)
from rea_book.models import (
    block_plain_text,
    make_block,
    make_run,
    merge_adjacent_runs,
    runs_to_text,
)
from rea_book.presets import (
    deep_merge,
    get_preset,
    list_presets,
    parse_token_overrides,
    recommend_presets,
    resolve_theme,
    theme_warnings,
)
from rea_book.utils import (
    ReaBookError,
    color_distance,
    contrast_ratio,
    detect_direction,
    friendly_font_name,
    guess_language_from_text,
    is_rtl_language,
    is_valid_hex_color,
    normalize_language,
    normalize_match_text,
    normalize_ws,
    safe_filename,
    slugify,
    text_similarity,
    truncate,
    word_count,
)


# ---------------------------------------------------------------------------
# utils
# ---------------------------------------------------------------------------


def test_slugify_supports_unicode_and_empty_fallback():
    assert slugify("The Art of Clear Thinking") == "the-art-of-clear-thinking"
    assert slugify("مدخل إلى الفلسفة") == "مدخل-إلى-الفلسفة"
    assert slugify("!!!") == "book"
    assert slugify("x" * 80, max_len=10) == "x" * 10
    assert slugify("  Hello,   World!  ") == "hello-world"


def test_language_and_direction_helpers():
    assert normalize_language("AR_eg") == "ar"
    assert normalize_language("en-US") == "en"
    assert normalize_language(None) is None
    assert is_rtl_language("ar") and is_rtl_language("fa") and is_rtl_language("he")
    assert not is_rtl_language("en")

    ar_text = "هذا نص عربي طويل يكفي للتعرف على اللغة والاتجاه."
    assert guess_language_from_text(ar_text) == "ar"
    assert guess_language_from_text("This is clearly an English sentence.") == "en"
    assert detect_direction(ar_text) == ("rtl", "ar")
    assert detect_direction("English sentence here.", "en") == ("ltr", "en")
    # Explicit LTR metadata is overridden by clearly RTL text.
    assert detect_direction(ar_text * 5, "fr")[0] == "rtl"


def test_color_helpers():
    assert is_valid_hex_color("#abc")
    assert is_valid_hex_color("#A1B2C3")
    assert not is_valid_hex_color("red")
    assert not is_valid_hex_color("#12345")
    assert color_distance("#000000", "#ffffff") == pytest.approx(441.67, abs=0.1)
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#777777", "#777777") == pytest.approx(1.0, abs=0.01)


def test_text_helpers():
    assert normalize_ws("  a\n\n b\tc  ") == "a b c"
    assert word_count("one two three") == 3
    assert word_count("") == 0
    assert normalize_match_text("الفَلسفة، هي  البحث!") == "الفلسفة هي البحث"
    assert text_similarity("Hello World", "hello, world!") == 1.0
    assert text_similarity("The Art of Clear Thinking", "The Art of Clear Thinking") == 1.0
    assert text_similarity("alpha", "omega") < 0.5
    assert truncate("hello world", 100) == "hello world"
    assert truncate("hello world", 8) == "hello w…"
    assert friendly_font_name("ABCDEF+SourceSerif4-Bold") == "SourceSerif4"
    assert friendly_font_name("Times New Roman Italic") == "Times New Roman"
    assert safe_filename("../weird:name?.txt") == "weird-name-.txt"


def test_rea_book_error_details_roundtrip():
    exc = ReaBookError("code_x", "Something failed", hint="Try again", details={"a": 1})
    assert exc.to_dict() == {
        "code": "code_x",
        "message": "Something failed",
        "hint": "Try again",
        "details": {"a": 1},
    }
    plain = ReaBookError("code_y", "No extras")
    assert plain.to_dict() == {"code": "code_y", "message": "No extras"}
    assert plain.details is None


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


def test_block_and_run_helpers():
    runs = [
        {"text": "Hello "},
        {"text": "world", "bold": True},
        {"text": "!"},
        {"text": "", "italic": True},
    ]
    assert runs_to_text(runs) == "Hello world!"
    assert runs_to_text(None, fallback="fallback") == "fallback"

    merged = merge_adjacent_runs(
        [
            {"text": "a", "bold": True},
            {"text": "b", "bold": True},
            {"text": "c"},
        ]
    )
    assert merged == [{"text": "ab", "bold": True}, {"text": "c"}]

    run = make_run("x", bold=True, link="https://example.com", underline=True, italic=False)
    assert run == {"text": "x", "link": "https://example.com", "bold": True, "underline": True}

    block = make_block("paragraph", "Some paragraph text", runs=runs)
    assert block["type"] == "paragraph"
    assert block["text"] == "Some paragraph text"
    assert block["runs"] == [{"text": "Hello "}, {"text": "world", "bold": True}, {"text": "!"}]
    assert block_plain_text(block) == "Hello world!"

    table = make_block("table", "", meta={"rows": [["A", "B"], ["1", "2"]]})
    assert "A" in block_plain_text(table) and "2" in block_plain_text(table)

    image = make_block("image", "A caption", meta={"alt": "Alt text"})
    assert "Alt text" in block_plain_text(image)


# ---------------------------------------------------------------------------
# i18n
# ---------------------------------------------------------------------------


def test_labels_and_study_kinds():
    en = i18n.labels_for("en")
    assert en["contents"] == "Contents"
    assert en["summary"] == "Summary"
    ar = i18n.labels_for("ar", "rtl")
    assert ar["contents"] == "المحتويات"
    assert ar["questions"] == "أسئلة للمراجعة"
    custom = i18n.labels_for("en", components={"toc_title": "Table of Contents"})
    assert custom["contents"] == "Table of Contents"
    fallback_rtl = i18n.labels_for("unknown", "rtl")
    assert fallback_rtl["contents"] == "المحتويات"
    assert i18n.study_kind_label("key_points", "ar", "rtl") == "النقاط الرئيسية"
    assert i18n.study_kind_label("key_points", "en") == "Key points"
    assert i18n.study_kind_label("weird_kind", "en") == "Weird Kind"
    assert i18n.STUDY_KINDS == ("summary", "key_points", "questions", "concepts")


# ---------------------------------------------------------------------------
# textfmt (Markdown rendering)
# ---------------------------------------------------------------------------


def test_escape_and_inline_markdown():
    assert textfmt.escape_md_text("<b>a & b</b> *x*") == "&lt;b&gt;a &amp; b&lt;/b&gt; \\*x\\*"
    runs = [
        {"text": "bold", "bold": True},
        {"text": " "},
        {"text": "italic", "italic": True},
        {"text": " "},
        {"text": "code", "code": True},
        {"text": " link", "link": "https://example.com"},
    ]
    md = textfmt.render_inline_md(runs)
    assert "**bold**" in md
    assert "*italic*" in md
    assert "`code`" in md
    assert "[ link](https://example.com)" in md
    assert textfmt.render_inline_md(None) == ""


def test_table_and_study_note_markdown():
    table = textfmt.render_table_md([["A", "B"], ["1", "2"]], header_rows=1, caption="My table")
    assert "| A | B |" in table
    assert "| --- | --- |" in table
    assert "| 1 | 2 |" in table
    assert "My table" in table

    note = make_block(
        "study_note",
        "- point one\n- point two",
        meta={"kind": "key_points", "generated": True},
    )
    md = textfmt.render_study_note_md(note, "Key points", "Study note")
    assert "Key points" in md
    assert "point one" in md


def test_block_markdown_for_common_types():
    assert textfmt.block_markdown(make_block("heading", "Title", level=2)) == "## Title"
    assert textfmt.block_markdown(make_block("paragraph", "Hello world")) == "Hello world"
    assert textfmt.block_markdown(make_block("quote", "Quoted")) == "> Quoted"
    assert textfmt.block_markdown(make_block("code", "x = 1", meta={"language": "python"})) == "```python\nx = 1\n```"
    assert textfmt.block_markdown(make_block("divider", "")) == "---"
    img = make_block("image", "caption", meta={"asset_id": "a1", "alt": "alt text"})
    md = textfmt.block_markdown(img, asset_path_fn=lambda aid: f"assets/{aid}.png")
    assert "![alt text](assets/a1.png)" in md
    fn = make_block("footnote", "note text", meta={"label": "1"})
    assert "note text" in textfmt.block_markdown(fn)
    li = make_block("list_item", "item", meta={"ordered": True, "start": 3})
    assert textfmt.block_markdown(li).startswith("3. ")
    epi = make_block("epigraph", "Wise words", meta={"attribution": "Someone"})
    assert "Wise words" in textfmt.block_markdown(epi) and "Someone" in textfmt.block_markdown(epi)


# ---------------------------------------------------------------------------
# presets & design
# ---------------------------------------------------------------------------


def test_builtin_presets_complete_and_valid():
    loaded = list_presets()
    ids = {p["id"] for p in loaded}
    assert {"modern-editorial", "classic-serif", "minimal-mono", "arabic-modern", "arabic-classic", "study-notes"} <= ids
    for info in loaded:
        preset = get_preset(info["id"])
        for section in ("page", "typography", "color", "components"):
            assert section in preset, f"{info['id']} missing {section}"
        theme = resolve_theme(preset, language="ar" if preset.get("direction") == "rtl" else "en")
        assert theme["warnings"] == []
        assert theme_warnings(theme) == []


def test_get_preset_unknown_raises_with_hint():
    with pytest.raises(ReaBookError) as exc:
        get_preset("does-not-exist")
    assert exc.value.code == "unknown_preset"
    assert "Available presets" in (exc.value.hint or "")


def test_token_overrides_parsing_and_merging():
    parsed = parse_token_overrides(
        [
            "color.accent=#8c6d3f",
            "typography.body_size_pt=11.5",
            "typography.body_font=Georgia, serif",
            "page.margin_inner_mm=20",
            "options.cover=false",
        ]
    )
    assert parsed["color"]["accent"] == "#8c6d3f"
    assert parsed["typography"]["body_size_pt"] == 11.5
    assert parsed["typography"]["body_font"].startswith("Georgia")
    assert parsed["page"]["margin_inner_mm"] == 20
    assert parsed["options"]["cover"] is False

    with pytest.raises(ReaBookError) as exc:
        parse_token_overrides(["no_equals_here"])
    assert exc.value.code == "invalid_token_override"
    with pytest.raises(ReaBookError) as exc:
        parse_token_overrides(["=value"])
    assert exc.value.code == "invalid_token_override"

    merged = deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 3}, "d": 4})
    assert merged == {"a": {"b": 3, "c": 2}, "d": 4}
    assert parse_token_overrides({"x": 1}) == {"x": 1}
    assert parse_token_overrides(None) == {}


def test_resolve_theme_overrides_and_rtl_fallbacks():
    theme = resolve_theme("modern-editorial", {"color": {"accent": "#8c6d3f"}, "typography": {"body_size_pt": 12}})
    assert theme["color"]["accent"] == "#8c6d3f"
    assert theme["typography"]["body_size_pt"] == 12
    assert theme["direction"] == "ltr"
    assert theme["warnings"] == []
    assert theme["preset"] == "modern-editorial"

    rtl = resolve_theme("modern-editorial", language="ar")
    assert rtl["direction"] == "rtl"
    assert rtl["typography"]["direction"] == "rtl"
    assert "Noto Naskh Arabic" in rtl["typography"]["body_font"]
    assert any("LTR" in w or "ltr" in w for w in rtl["warnings"])
    assert rtl["components"]["toc_title"] == "المحتويات"

    custom = resolve_theme("arabic-modern", {"color": {"accent": "@missing_color"}}, language="ar")
    assert any("Unresolved color reference" in w for w in custom["warnings"])

    warn_theme = resolve_theme("minimal-mono")
    warn_theme["page"]["width_mm"] = 0
    warn_theme["typography"]["body_size_pt"] = -1
    warn_theme["color"]["text"] = "not-a-color"
    warnings = theme_warnings(warn_theme)
    assert any("page.width_mm" in w for w in warnings)
    assert any("body_size_pt" in w for w in warnings)
    assert any("color.text" in w for w in warnings)


def test_custom_preset_file_and_errors(tmp_path: Path):
    yaml_path = tmp_path / "my-preset.yaml"
    yaml_path.write_text(
        "\n".join(
            [
                "id: my-custom",
                "label: My Custom",
                "direction: ltr",
                "page:",
                "  width_mm: 210",
                "  height_mm: 297",
                "  margin_top_mm: 20",
                "  margin_bottom_mm: 20",
                "  margin_inner_mm: 20",
                "  margin_outer_mm: 20",
                "typography:",
                "  body_font: Georgia",
                "  heading_font: Georgia",
                "  ui_font: Arial",
                "  title_font: Georgia",
                "  body_size_pt: 11",
                "  body_leading: 1.5",
                "  body_align: left",
                "  heading_scale: 1.25",
                "color:",
                "  text: '#111111'",
                "  background: '#ffffff'",
                "  accent: '#334455'",
                "components: {}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    data = presets.load_preset_file(yaml_path)
    assert data["id"] == "my-custom"
    assert data["label"] == "My Custom"
    listed = presets.list_presets([str(yaml_path)])
    assert "my-custom" in {p["id"] for p in listed}
    theme = resolve_theme(data, language="en")
    assert theme["preset"] == "my-custom"

    bad = tmp_path / "bad.yaml"
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ReaBookError) as exc:
        presets.load_preset_file(bad)
    assert exc.value.code == "invalid_preset"
    with pytest.raises(ReaBookError) as exc:
        presets.load_preset_file(tmp_path / "missing.yaml")
    assert exc.value.code == "preset_file_missing"


def test_recommend_presets_prefers_matching_direction_and_language():
    ar = recommend_presets("ar", "rtl", limit=2)
    assert ar and ar[0]["direction"] == "rtl"
    assert any(r["id"].startswith("arabic") for r in ar)
    en = recommend_presets("en", "ltr", limit=3)
    assert en and en[0]["direction"] == "ltr"
    study = recommend_presets("en", "ltr", query="study", limit=3)
    assert all(p["direction"] == "ltr" for p in study)
    assert any(p["direction"] == "ltr" for p in study)


def test_default_design_and_document_metadata_helpers():
    doc = {
        "metadata": {"title": "T", "language": "ar"},
        "source": {"design": {"direction": "rtl", "font_hints": ["Amiri"], "page_size": [148, 210]}},
        "blocks": [
            make_block("heading", "الفصل الأول", level=1),
            make_block("paragraph", "نص عربي هنا."),
        ],
        "design": {},
    }
    assert document_language(doc) == "ar"
    assert document_direction(doc) == "rtl"
    design = default_design(doc)
    assert design["preset"].startswith("arabic")
    assert design["options"] == DEFAULT_OPTIONS
    design_custom = default_design(doc, preset="minimal-mono", overrides={"color": {"accent": "#112233"}}, options={"toc": False})
    assert design_custom["preset"] == "minimal-mono"
    assert design_custom["options"]["toc"] is False
    doc["design"] = design_custom
    theme = resolve_workspace_theme(doc)
    assert theme["direction"] == "rtl"  # book direction wins over an LTR preset
    assert theme["preset"] == "minimal-mono"
    desc = describe_theme(theme)
    assert desc["id"] == "minimal-mono"
    summary = source_design_summary(doc)
    assert summary["direction"] == "rtl"
    assert summary["notes"]
