from __future__ import annotations

import re
import ast
from dataclasses import dataclass
from typing import Any


CAPABILITIES = ("icu", "maternity", "emergency", "oncology", "trauma", "nicu")
MAX_SCORE = 6
MAX_FACILITY_NAME_LENGTH = 60

TRUST_STRONG = "strong evidence"
TRUST_PARTIAL = "partial evidence"
TRUST_WEAK = "weak evidence"
TRUST_NO_CLAIM = "no claim"

HIGH_CONFIDENCE_FIELDS = {"capability", "specialties", "procedure", "equipment"}
MEDIUM_CONFIDENCE_FIELDS = {"description", "facilityTypeId", "organization_type"}

EVIDENCE_FIELDS = (
    "capability",
    "specialties",
    "procedure",
    "equipment",
    "description",
    "facilityTypeId",
    "organization_type",
    "name",
)


@dataclass(frozen=True)
class EvidenceRule:
    capability: str
    pattern: str
    rule_strength: str
    reason: str


CAPABILITY_RULES: tuple[EvidenceRule, ...] = (
    EvidenceRule("icu", r"\bicu\b|intensive\s*care|intensivecare|critical\s*care|criticalcare", "strong", "ICU or intensive care term"),
    EvidenceRule("icu", r"ventilator|mechanical\s*ventilation|critical\s*care\s*medicine", "strong", "critical care equipment or specialty"),
    EvidenceRule("icu", r"high\s*dependency\s*unit|\bhdu\b", "weak", "adjacent critical care term"),
    EvidenceRule("maternity", r"maternity|maternal|obstetric|obstetrics|gynecology\s*and\s*obstetrics", "strong", "maternity or obstetrics term"),
    EvidenceRule("maternity", r"gynaecology|gynecology|labou?r\s*room|delivery\s*room|institutional\s*birth", "strong", "birth service term"),
    EvidenceRule("maternity", r"family\s*planning|antenatal|postnatal", "weak", "maternal health adjacent term"),
    EvidenceRule("emergency", r"emergency\s*medicine|emergencymedicine|emergency\s*department|accident\s*and\s*emergency", "strong", "emergency service term"),
    EvidenceRule("emergency", r"\b24x?7\b.*emergency|emergency\s*ward|casualty\s*room", "strong", "round-the-clock emergency or casualty term"),
    EvidenceRule("emergency", r"ambulance|urgent\s*care", "weak", "emergency-adjacent term"),
    EvidenceRule("oncology", r"oncology|oncologist|cancer\s*(care|centre|center|treatment|institute)|radiotherapy", "strong", "oncology or cancer care term"),
    EvidenceRule("oncology", r"chemotherapy|medical\s*oncology|surgical\s*oncology|gynecologicaloncology", "strong", "oncology specialty or treatment term"),
    EvidenceRule("oncology", r"palliative|tumou?r|radiation", "weak", "oncology-adjacent term"),
    EvidenceRule("trauma", r"trauma\s*(centre|center|care|surgery|unit)|burn\s*and\s*trauma|burnandtrauma", "strong", "trauma service term"),
    EvidenceRule("trauma", r"head\s*injury|spinal\s*trauma|emergency\s*surger", "strong", "trauma procedure term"),
    EvidenceRule("trauma", r"trauma\s*(counsel|therapy|informed|mental)", "suspicious", "non-acute trauma context"),
    EvidenceRule("trauma", r"orthopedic\s*trauma|accident", "weak", "trauma-adjacent term"),
    EvidenceRule("nicu", r"\bnicu\b|neonatal\s*intensive\s*care|neonatalintensivecare", "strong", "NICU term"),
    EvidenceRule("nicu", r"neonatology|neonatologyperinatalmedicine|newborn\s*intensive", "strong", "neonatology term"),
    EvidenceRule("nicu", r"nursery\s*services|newborn|neonatal", "weak", "newborn care adjacent term"),
)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


def normalize_facility_name(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def is_valid_facility_name(value: Any) -> bool:
    return len(normalize_facility_name(value)) <= MAX_FACILITY_NAME_LENGTH


def field_confidence(field_name: str) -> str:
    if field_name in HIGH_CONFIDENCE_FIELDS:
        return "high"
    if field_name in MEDIUM_CONFIDENCE_FIELDS:
        return "medium"
    return "low"


def evidence_strength(field_name: str, rule_strength: str) -> str:
    if rule_strength == "suspicious":
        return "suspicious"
    if rule_strength == "strong" and field_confidence(field_name) in {"high", "medium"}:
        return "strong"
    return "weak"


def evidence_score(match_strength: str) -> int:
    if match_strength == "strong":
        return 3
    if match_strength == "weak":
        return 1
    return 0


def capped_score(evidence: list[dict[str, Any]]) -> int:
    return min(MAX_SCORE, sum(int(item.get("score", 0)) for item in evidence))


def unique_items(values: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        key = normalize_text(value)
        if key in seen:
            continue
        seen.add(key)
        unique.append(value)
    return tuple(unique)


def dedupe_matched_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        candidates = [str(item).strip() for item in value]
    else:
        raw = str(value).strip()
        candidates = []
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = ast.literal_eval(raw)
            except (SyntaxError, ValueError):
                parsed = None
            if isinstance(parsed, (list, tuple, set)):
                candidates = [str(item).strip() for item in parsed]
        if not candidates:
            candidates = [part.strip().strip("\"'") for part in re.split(r"\s*(?:,|\||;)\s*", raw)]

    seen: set[str] = set()
    unique: list[str] = []
    for item in candidates:
        if not item:
            continue
        key = normalize_text(item)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return ", ".join(unique) if len(unique) > 1 else (unique[0] if unique else str(value).strip())


def find_evidence(record: dict[str, Any], fields: tuple[str, ...] = EVIDENCE_FIELDS) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    for field_name in unique_items(fields):
        text = normalize_text(record.get(field_name))
        if not text:
            continue
        for rule in CAPABILITY_RULES:
            if not re.search(rule.pattern, text):
                continue
            key = (field_name, rule.capability, rule.reason)
            if key in seen:
                continue
            seen.add(key)
            strength = evidence_strength(field_name, rule.rule_strength)
            evidence.append(
                {
                    "capability": rule.capability,
                    "source_field": field_name,
                    "matched_text": dedupe_matched_text(record.get(field_name))[:500],
                    "match_strength": strength,
                    "evidence_reason": rule.reason,
                    "score": evidence_score(strength),
                }
            )
    return evidence


def trust_signal(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return TRUST_NO_CLAIM

    strong_count = sum(1 for item in evidence if item["match_strength"] == "strong")
    strong_source_fields = {
        str(item["source_field"]) for item in evidence if item["match_strength"] == "strong" and item.get("source_field")
    }
    score = capped_score(evidence)

    if len(strong_source_fields) >= 2 or (strong_count >= 2 and score >= 4 and len(strong_source_fields) >= 2):
        return TRUST_STRONG
    if strong_count >= 1 or score >= 2:
        return TRUST_PARTIAL
    return TRUST_WEAK


def capability_rule_rows() -> list[dict[str, str]]:
    return [
        {
            "capability": rule.capability,
            "pattern": rule.pattern,
            "rule_strength": rule.rule_strength,
            "reason": rule.reason,
        }
        for rule in CAPABILITY_RULES
    ]
