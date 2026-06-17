from facilities_tracker.capabilities import (
    CAPABILITIES,
    TRUST_NO_CLAIM,
    TRUST_PARTIAL,
    TRUST_STRONG,
    TRUST_WEAK,
    capped_score,
    dedupe_matched_text,
    find_evidence,
    is_valid_facility_name,
    trust_signal,
    unique_items,
)


def _by_capability(record: dict[str, str], capability: str):
    return [item for item in find_evidence(record) if item["capability"] == capability]


def test_tracks_required_capabilities():
    assert CAPABILITIES == ("icu", "maternity", "emergency", "oncology", "trauma", "nicu")


def test_strong_evidence_from_multiple_internal_fields():
    record = {
        "name": "City Hospital",
        "specialties": '["criticalCareMedicine", "emergencyMedicine"]',
        "equipment": '["Intensive Care Units", "Ventilators"]',
    }

    evidence = _by_capability(record, "icu")

    assert len(evidence) >= 2
    assert trust_signal(evidence) == TRUST_STRONG


def test_partial_evidence_from_single_explicit_field():
    record = {"capability": '["10-bed Neonatal Intensive Care Unit (NICU)"]'}

    evidence = _by_capability(record, "nicu")

    assert len(evidence) >= 1
    assert trust_signal(evidence) == TRUST_PARTIAL


def test_weak_evidence_for_non_acute_trauma_context():
    record = {"description": "Community trauma counseling and mental health support center."}

    evidence = _by_capability(record, "trauma")

    assert len(evidence) >= 1
    assert trust_signal(evidence) == TRUST_WEAK


def test_no_claim_when_no_capability_terms_match():
    record = {"name": "Sunrise Pharmacy", "description": "Outpatient medicine counter."}

    assert trust_signal(find_evidence(record)) == TRUST_NO_CLAIM


def test_score_is_capped_at_six():
    evidence = [{"score": 3}, {"score": 3}, {"score": 3}, {"score": 1}]

    assert capped_score(evidence) == 6


def test_facility_name_length_validation_trims_whitespace():
    assert is_valid_facility_name("A" * 60)
    assert is_valid_facility_name(f"  {'A' * 60}  ")
    assert not is_valid_facility_name("A" * 61)


def test_unique_items_removes_duplicate_extraction_fields():
    assert unique_items(("equipment", "equipment", "Equipment", "specialties")) == ("equipment", "specialties")


def test_find_evidence_deduplicates_requested_field_list():
    record = {"equipment": "Ventilator support"}

    evidence = find_evidence(record, fields=("equipment", "equipment", "Equipment"))

    assert len([item for item in evidence if item["capability"] == "icu"]) == 1


def test_dedupe_matched_text_removes_repeated_list_entities():
    text = '["internalMedicine", "internalMedicine", "criticalCareMedicine", "internalMedicine"]'

    assert dedupe_matched_text(text) == "internalMedicine, criticalCareMedicine"


def test_find_evidence_uses_deduped_matched_text():
    record = {"specialties": '["internalMedicine", "internalMedicine", "criticalCareMedicine", "criticalCareMedicine"]'}

    evidence = _by_capability(record, "icu")

    assert evidence
    assert evidence[0]["matched_text"].count("internalMedicine") == 1
    assert evidence[0]["matched_text"].count("criticalCareMedicine") == 1


def test_url_fields_are_not_used_for_evidence_extraction():
    record = {
        "websites": "https://example.org/icu",
        "officialWebsite": "https://example.org/oncology",
        "source_urls": "https://example.org/trauma",
    }

    assert find_evidence(record) == []
