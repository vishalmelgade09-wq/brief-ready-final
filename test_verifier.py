from app.verifier import find_evidence


def test_exact_match_returns_span():
    t = "Build a modern website quickly."
    m = find_evidence(t, "Build a modern website")
    assert (m.start, m.end, m.text) == (0, 22, "Build a modern website")


def test_whitespace_and_wrapping_quotes_tolerated():
    t = "We need\n a  login   page"
    assert find_evidence(t, '"a login page"').text == "a  login   page"


def test_paraphrase_case_and_partial_words_rejected():
    t = "Build a modern website"
    assert find_evidence(t, "Create a modern website") is None
    assert find_evidence(t, "build a modern website") is None
    assert find_evidence(t, "moder") is None
    assert find_evidence(t, "Build ... website") is None
    assert find_evidence(t, "   ") is None
