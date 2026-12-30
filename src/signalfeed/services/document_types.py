"""Detect the document type from a file name."""

from __future__ import annotations

DOC_TYPE_INVESTOR_PRESENTATION = "investor_presentation"
DOC_TYPE_CONCALL_TRANSCRIPT = "concall_transcript"
DOC_TYPE_SHAREHOLDING = "shareholding"
DOC_TYPE_ANNOUNCEMENT = "announcement"
DOC_TYPE_OTHER = "other"

NAME_TYPES = (
    ("investor_presentation", DOC_TYPE_INVESTOR_PRESENTATION),
    ("concall_transcript", DOC_TYPE_CONCALL_TRANSCRIPT),
    ("shareholding", DOC_TYPE_SHAREHOLDING),
    ("announcement", DOC_TYPE_ANNOUNCEMENT),
)
PRESENTATION_WORDS = ("presentation", "ppt", "slide")
TRANSCRIPT_WORDS = ("concall", "transcript", "earnings call", "analyst call")


def detect_document_type(file_name: str) -> str:
    """Return the document type found in the file name, or 'other'."""
    lowered = file_name.lower()
    for token, doc_type in NAME_TYPES:
        if token in lowered:
            return doc_type
    if any(word in lowered for word in PRESENTATION_WORDS):
        return DOC_TYPE_INVESTOR_PRESENTATION
    if any(word in lowered for word in TRANSCRIPT_WORDS):
        return DOC_TYPE_CONCALL_TRANSCRIPT
    return DOC_TYPE_OTHER
