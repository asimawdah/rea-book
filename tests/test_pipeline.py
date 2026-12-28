"""End-to-end pipeline tests: analyze → inspect → rights → export → audit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rea_book import pipeline
from rea_book.analysis import BOOKMD_FILE, DOCUMENT_FILE
from rea_book.utils import ReaBookError


@pytest.mark.parametrize(
    "fixture_name",
    ["book_md", "book_html", "book_txt", "book_docx", "book_pdf", "book_epub"],
)
def test_analyze_creates_workspace(request: pytest.FixtureRequest, fixture_name: str, tmp_path: Path) -> None:
    source: Path = request.getfixturevalue(fixture_name)
    ws = tmp_path / f"ws_{fixture_name}"
    result = pipeline.analyze_book(source, ws)
    assert ws.is_dir()
    assert (ws / DOCUMENT_FILE).is_file()
    assert (ws / BOOKMD_FILE).is_file()
    assert result["stats"]["blocks"] > 0
    assert result["rights"]["mode"] == "layout_restoration"
    assert result["export_allowed"] is False


def test_export_blocked_until_authorized(ws_md: Path) -> None:
    with pytest.raises(ReaBookError) as exc:
        pipeline.export_workspace(ws_md, fmt=["html"])
    assert exc.value.code == "rights_not_authorized"


def test_export_all_formats_after_authorize(authorized_ws: Path) -> None:
    result = pipeline.export_workspace(authorized_ws, fmt="all")
    formats = {item["format"] for item in result["exports"]}
    assert {"html", "md", "docx", "epub"} <= formats
    for item in result["exports"]:
        path = authorized_ws / item["output"]
        assert path.is_file(), item
        assert item["bytes"] > 0


def test_outline_and_review(ws_md: Path) -> None:
    outline = pipeline.outline_workspace(ws_md)
    assert outline["stats"]["blocks"] > 0
    doc_before = json.loads((ws_md / DOCUMENT_FILE).read_text(encoding="utf-8"))
    first_id = doc_before["blocks"][0]["id"]
    pipeline.review_approve(ws_md, first_id, note="test approve")
    outline_after = pipeline.outline_workspace(ws_md)
    assert len(outline_after["review_queue"]) <= len(outline["review_queue"])


def test_structure_only_omits_source_copy(book_md: Path, tmp_path: Path) -> None:
    ws = tmp_path / "ws_structure"
    result = pipeline.analyze_book(book_md, ws, mode="structure_only")
    assert result["rights"]["mode"] == "structure_only"
    source_dir = ws / "source"
    assert not source_dir.exists() or not any(source_dir.iterdir())
    doc = json.loads((ws / DOCUMENT_FILE).read_text(encoding="utf-8"))
    expressive = [b for b in doc["blocks"] if b.get("type") in ("paragraph", "list_item", "quote")]
    assert not expressive


def test_study_offline_scaffold(ws_md: Path) -> None:
    pipeline.set_rights(ws_md, mode="study_edition")
    study = pipeline.generate_study(ws_md, offline=True, kinds=["summary"])
    assert study["notes_added"] >= 1
    doc = json.loads((ws_md / DOCUMENT_FILE).read_text(encoding="utf-8"))
    notes = [b for b in doc["blocks"] if b.get("type") == "study_note"]
    assert notes


def test_audit_passes_authorized_export(authorized_ws: Path) -> None:
    pipeline.export_workspace(authorized_ws, fmt=["html", "md"])
    audit = pipeline.audit_workspace(authorized_ws)
    summary = audit["summary"]
    assert summary["errors"] == 0