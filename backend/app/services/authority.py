"""Deterministic document authority and source-class detection.

Only explicit markers are read: YAML-style front matter and filename/title
markers. Staleness is never inferred from prose, so a current document that
quotes an older value is not demoted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

AUTHORITY_CURRENT = "current"
AUTHORITY_SUPERSEDED = "superseded"
AUTHORITY_DRAFT = "draft"
AUTHORITY_UNKNOWN = "unknown"

SOURCE_OFFICIAL = "official"
SOURCE_INTERNAL = "internal"
SOURCE_COMMUNITY = "community"
SOURCE_UNKNOWN = "unknown"

# Lower rank wins. `unknown` is neutral so unmarked documents keep today's behaviour.
TIER_RANK = {AUTHORITY_CURRENT: 0, AUTHORITY_UNKNOWN: 0, AUTHORITY_DRAFT: 1, AUTHORITY_SUPERSEDED: 2}
# Soft multipliers: a community chunk still surfaces when nothing official exists.
SOURCE_WEIGHT = {SOURCE_OFFICIAL: 1.0, SOURCE_UNKNOWN: 1.0, SOURCE_INTERNAL: 0.85, SOURCE_COMMUNITY: 0.6}

_FRONT_MATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FIELD = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$", re.MULTILINE)

_SUPERSEDED_STATUS = {"superseded", "archived", "obsolete", "retired", "deprecated"}
_DRAFT_STATUS = {"draft", "proposed", "wip"}
_CURRENT_STATUS = {"current", "active", "published", "approved"}
_UNVERIFIED_STATUS = {"unverified", "unconfirmed"}

# Underscores are word characters, so filenames like `tariff_2025_archived.md`
# need alphanumeric boundaries rather than `\b`.
_SUPERSEDED_TITLE = re.compile(r"(?<![a-z0-9])(archived|superseded|obsolete|retired|deprecated)(?![a-z0-9])", re.IGNORECASE)
_DRAFT_TITLE = re.compile(r"(?<![a-z0-9])(draft|wip|proposed)(?![a-z0-9])", re.IGNORECASE)
_COMMUNITY_TITLE = re.compile(r"(?<![a-z0-9])(community|forum|reviews?|testimonials?|social)(?![a-z0-9])", re.IGNORECASE)
_INTERNAL_TITLE = re.compile(r"(?<![a-z0-9])(internal|memo|emails?|notes)(?![a-z0-9])", re.IGNORECASE)

# Bare years are NOT history markers: questions are full of "as of 17 December 2026".
_HISTORY_MARKERS = re.compile(
    r"\b(archived|previous|previously|formerly|historically|legacy|superseded|used\s+to)\b"
    r"|\bold(?:er)?\s+(?:policy|tariff|prices?|brochure|rates?|terms|document|version|plan)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


@dataclass(frozen=True)
class DocumentAuthority:
    authority: str
    authority_source: str
    authority_confidence: float
    source_class: str
    source_class_source: str
    source_class_confidence: float
    valid_from: str | None = None
    valid_to: str | None = None
    superseded_by: str | None = None

    def to_metadata(self) -> dict:
        return {
            "authority": self.authority,
            "authority_source": self.authority_source,
            "authority_confidence": self.authority_confidence,
            "source_class": self.source_class,
            "source_class_source": self.source_class_source,
            "source_class_confidence": self.source_class_confidence,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "superseded_by": self.superseded_by,
        }

    def chunk_metadata(self) -> dict:
        """The subset every chunk carries, so later chunks keep the document's status."""
        return {"authority": self.authority, "source_class": self.source_class, "valid_to": self.valid_to}


def parse_front_matter(content: str) -> dict[str, str]:
    match = _FRONT_MATTER.match(content[:4000])
    if not match:
        return {}
    fields: dict[str, str] = {}
    for key, value in _FIELD.findall(match.group(1)):
        cleaned = value.strip().strip("'\"")
        if cleaned:
            fields[key.lower()] = cleaned
    return fields


def detect(filename: str, content: str) -> DocumentAuthority:
    fields = parse_front_matter(content)
    label = " ".join(filter(None, [fields.get("title"), filename]))

    status = (fields.get("status") or "").lower()
    visibility = (fields.get("visibility") or "").lower()

    authority, authority_source, authority_confidence = _authority_from_status(status)
    if authority == AUTHORITY_UNKNOWN:
        authority, authority_source, authority_confidence = _authority_from_title(label)

    source_class, source_source, source_confidence = _source_from_markers(status, visibility, label)

    return DocumentAuthority(
        authority=authority,
        authority_source=authority_source,
        authority_confidence=authority_confidence,
        source_class=source_class,
        source_class_source=source_source,
        source_class_confidence=source_confidence,
        valid_from=_iso_date(fields.get("effective_date")),
    )


def _authority_from_status(status: str) -> tuple[str, str, float]:
    if status in _SUPERSEDED_STATUS:
        return AUTHORITY_SUPERSEDED, "front_matter", 1.0
    if status in _DRAFT_STATUS:
        return AUTHORITY_DRAFT, "front_matter", 1.0
    if status in _CURRENT_STATUS:
        return AUTHORITY_CURRENT, "front_matter", 1.0
    return AUTHORITY_UNKNOWN, "front_matter", 0.0


def _authority_from_title(label: str) -> tuple[str, str, float]:
    if _SUPERSEDED_TITLE.search(label):
        return AUTHORITY_SUPERSEDED, "title", 0.9
    if _DRAFT_TITLE.search(label):
        return AUTHORITY_DRAFT, "title", 0.9
    return AUTHORITY_UNKNOWN, "none", 0.0


def _source_from_markers(status: str, visibility: str, label: str) -> tuple[str, str, float]:
    if status in _UNVERIFIED_STATUS:
        if visibility == "internal":
            return SOURCE_INTERNAL, "front_matter", 0.95
        return SOURCE_COMMUNITY, "front_matter", 0.95
    if visibility == "internal":
        return SOURCE_INTERNAL, "front_matter", 0.95
    if _COMMUNITY_TITLE.search(label):
        return SOURCE_COMMUNITY, "title", 0.85
    if _INTERNAL_TITLE.search(label):
        return SOURCE_INTERNAL, "title", 0.85
    return SOURCE_UNKNOWN, "none", 0.0


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def tier_rank(metadata: dict | None) -> int:
    return TIER_RANK.get(str((metadata or {}).get("authority") or ""), 0)


def source_weight(metadata: dict | None) -> float:
    return SOURCE_WEIGHT.get(str((metadata or {}).get("source_class") or ""), 1.0)


def is_history_query(text: str) -> bool:
    """Conservative: a false positive is worse than a false negative."""
    return bool(_HISTORY_MARKERS.search(text))


def query_year(text: str) -> int | None:
    match = _YEAR.search(text)
    return int(match.group(0)) if match else None


def authority_label(metadata: dict | None) -> str:
    """Compact label used in prompts; empty when there is nothing to say."""
    data = metadata or {}
    parts = []
    authority = str(data.get("authority") or "")
    if authority and authority != AUTHORITY_UNKNOWN:
        parts.append(authority)
    source = str(data.get("source_class") or "")
    if source and source != SOURCE_UNKNOWN:
        parts.append(f"source={source}")
    valid_to = data.get("valid_to")
    if valid_to:
        parts.append(f"valid_to={valid_to}")
    return " ".join(parts)


def covers_year(metadata: dict | None, year: int | None) -> bool:
    if year is None:
        return False
    data = metadata or {}
    start = _iso_date(data.get("valid_from"))
    end = _iso_date(data.get("valid_to"))
    lower = int(start[:4]) if start else None
    upper = int(end[:4]) if end else None
    return (lower is None or lower <= year) and (upper is None or year <= upper)
