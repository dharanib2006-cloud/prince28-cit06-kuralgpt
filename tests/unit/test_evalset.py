from kuralgpt.retrieval.evalset import matches


def test_matches_kural_using_metadata_when_document_name_differs():
    expected = {"doc": "thirukkural.json", "kural_no": 291}
    row = {
        "document": "Thirukkural 291",
        "url": "https://github.com/tk120404/thirukkural",
        "kural_no": 291,
    }
    assert matches(expected, row)


def test_rejects_wrong_kural_number():
    expected = {"doc": "thirukkural.json", "kural_no": 291}
    row = {
        "document": "Thirukkural 293",
        "url": "https://github.com/tk120404/thirukkural",
        "kural_no": 293,
    }
    assert not matches(expected, row)


def test_matches_adhikaram_using_tamil_metadata():
    expected = {"doc": "thirukkural.json", "adhikaram": "நட்பு"}
    row = {
        "document": "Thirukkural 781",
        "url": "https://github.com/tk120404/thirukkural",
        "kural_no": 781,
        "adhikaram": "நட்பு",
    }
    assert matches(expected, row)


def test_document_only_matching_remains_strict():
    expected = {"doc": "thirukkural.json"}
    matching_row = {"document": "Thirukkural JSON"}
    different_row = {"document": "Other document"}
    assert matches(expected, matching_row)
    assert not matches(expected, different_row)
