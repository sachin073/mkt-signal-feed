"""Static, rule-based announcement filtering. No AI or external models."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

ACTION_DOWNLOAD = "DOWNLOAD"
ACTION_SKIP = "SKIP"


@dataclass
class KeywordRule:
    name: str
    keywords: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class AnnouncementRules:
    default_action: str
    exclusions: tuple[KeywordRule, ...] = ()
    inclusions: tuple[KeywordRule, ...] = ()


@dataclass(frozen=True, slots=True)
class FilterDecision:
    action: str
    rule: str
    matched_keyword: str = ""


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _parse_inline_list(value: str) -> list[str]:
    inner = value.strip()
    if not (inner.startswith("[") and inner.endswith("]")):
        return []
    return [
        _unquote(part)
        for part in inner[1:-1].split(",")
        if _unquote(part)
    ]


def _parse_rules_yaml(text: str) -> AnnouncementRules:
    default_action = ACTION_SKIP
    sections: dict[str, list[KeywordRule]] = {
        "exclusions": [],
        "inclusions": [],
    }
    section: str | None = None
    current: KeywordRule | None = None
    reading_keywords = False
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        stripped = raw_line.strip()
        indented = raw_line[:1].isspace()
        if not indented and ":" in stripped:
            key, value = stripped.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "default_action":
                default_action = (_unquote(value) or ACTION_SKIP).upper()
                section = None
            elif key in sections:
                section = key
            else:
                section = None
            current = None
            reading_keywords = False
            continue
        if section is None:
            continue
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            if reading_keywords and current is not None:
                keyword = _unquote(item)
                if keyword:
                    current.keywords.append(keyword)
                continue
            if item.lower().startswith("name:"):
                name = _unquote(item.split(":", 1)[1])
                current = KeywordRule(name=name or "rule")
                sections[section].append(current)
                reading_keywords = False
            continue
        if stripped.lower().startswith("keywords:") and current is not None:
            value = stripped.split(":", 1)[1].strip()
            inline = _parse_inline_list(value)
            if inline:
                current.keywords.extend(inline)
                reading_keywords = False
            else:
                reading_keywords = True
    return AnnouncementRules(
        default_action=default_action,
        exclusions=tuple(sections["exclusions"]),
        inclusions=tuple(sections["inclusions"]),
    )


def load_announcement_rules(path: Path | str) -> AnnouncementRules:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Announcement rules file not found: {file_path}")
    return _parse_rules_yaml(file_path.read_text(encoding="utf-8"))


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _match_rules(
    rules: tuple[KeywordRule, ...], text: str
) -> tuple[KeywordRule, str] | None:
    for rule in rules:
        for keyword in rule.keywords:
            normalized = _normalize(keyword)
            if normalized and normalized in text:
                return rule, keyword
    return None


def evaluate_announcement(
    rules: AnnouncementRules, title: str, category: str
) -> FilterDecision:
    """Check exclusions first, then inclusions, then the default action."""
    text = _normalize(f"{title} {category}")
    excluded = _match_rules(rules.exclusions, text)
    if excluded is not None:
        rule, keyword = excluded
        return FilterDecision(
            ACTION_SKIP, f"excluded:{rule.name}", keyword
        )
    included = _match_rules(rules.inclusions, text)
    if included is not None:
        rule, keyword = included
        return FilterDecision(ACTION_DOWNLOAD, rule.name, keyword)
    return FilterDecision(rules.default_action, "default")
