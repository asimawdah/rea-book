"""Small UI-label catalogue (English/Arabic-first) for exports and study notes."""

from __future__ import annotations

from typing import Any

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "contents": "Contents",
        "notes": "Notes",
        "chapter": "Chapter",
        "footnote": "Footnote",
        "study_note": "Study note",
        "summary": "Summary",
        "key_points": "Key points",
        "questions": "Review questions",
        "concepts": "Key concepts",
        "table": "Table",
        "figure": "Figure",
        "generated_note": "Generated study note",
    },
    "ar": {
        "contents": "المحتويات",
        "notes": "الملاحظات",
        "chapter": "الفصل",
        "footnote": "حاشية",
        "study_note": "ملاحظة دراسية",
        "summary": "الملخص",
        "key_points": "النقاط الرئيسية",
        "questions": "أسئلة للمراجعة",
        "concepts": "المفاهيم الأساسية",
        "table": "جدول",
        "figure": "شكل",
        "generated_note": "ملاحظة دراسية مُولّدة",
    },
}

STUDY_KINDS = ("summary", "key_points", "questions", "concepts")


def labels_for(language: str | None, direction: str = "ltr", components: dict[str, Any] | None = None) -> dict[str, str]:
    lang = (language or "").lower().split("-")[0]
    if lang in LABELS:
        base = dict(LABELS[lang])
    elif direction == "rtl":
        base = dict(LABELS["ar"])
    else:
        base = dict(LABELS["en"])
    comp = components or {}
    if comp.get("toc_title"):
        base["contents"] = str(comp["toc_title"])
    if comp.get("notes_title"):
        base["notes"] = str(comp["notes_title"])
    if comp.get("chapter_kicker_label"):
        base["chapter"] = str(comp["chapter_kicker_label"])
    return base


def study_kind_label(kind: str, language: str | None, direction: str = "ltr") -> str:
    labels = labels_for(language, direction)
    return labels.get(kind, kind.replace("_", " ").title())
