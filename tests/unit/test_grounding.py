from kuralgpt.rag.grounding import REFUSAL, check


def test_supported_answer_is_grounded():
    answer = "Thirukkural teaches kindness [1]."
    sources = {1: "Thirukkural teaches kindness and compassion."}

    report = check(answer, sources)

    assert report.grounded is True
    assert report.cited == [1]


def test_unknown_source_is_detected():
    answer = "Thirukkural teaches kindness [2]."
    sources = {1: "Thirukkural teaches kindness and compassion."}

    report = check(answer, sources)

    assert report.grounded is False
    assert report.unknown == [2]


def test_unsupported_sentence_is_detected():
    answer = "Thirukkural teaches kindness [1]."
    sources = {1: "The document discusses mathematics and science."}

    report = check(answer, sources)

    assert report.grounded is False
    assert report.claims[0].supported is False


def test_uncited_sentence_is_not_grounded():
    answer = "Thirukkural teaches kindness."
    sources = {1: "Thirukkural teaches kindness and compassion."}

    report = check(answer, sources)

    assert report.grounded is False
    assert report.summary()["uncited"] == 1


def test_refusal_is_grounded():
    report = check(REFUSAL, {})

    assert report.refused is True
    assert report.grounded is True


def test_every_cited_sentence_must_be_supported():
    answer = "Thirukkural teaches kindness [1]. The document explains quantum physics [1]."
    sources = {1: "Thirukkural teaches kindness and compassion."}

    report = check(answer, sources)

    assert report.grounded is False
    assert len(report.claims) == 2
    assert report.claims[0].supported is True
    assert report.claims[1].supported is False
