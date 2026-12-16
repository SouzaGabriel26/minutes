"""Matching action items to the ground truth by quote, without the judge."""

from minutes.domain.summary import ActionItem, Evidence
from minutes.evals.quote_match import match_by_quote, quotes_overlap


def test_shared_run_of_words_matches_across_case_and_accents() -> None:
    assert quotes_overlap(
        "Eu faço o teste de carga hoje", "vou fazer o TESTE DE CARGA hoje à tarde"
    )


def test_common_short_phrases_do_not_match() -> None:
    assert not quotes_overlap("I'll do it tomorrow morning", "I'll do the review")


def test_a_short_quote_must_appear_whole() -> None:
    assert quotes_overlap("on it", "Sure, on it.")
    assert not quotes_overlap("on it", "it is on")


def test_empty_quotes_never_match() -> None:
    assert not quotes_overlap("!!", "anything")


def test_match_by_quote_lists_the_gold_ids_and_ignores_owners() -> None:
    items = [
        ActionItem(
            "Them (Speaker 3)", "Change CI", "today", Evidence(0, "change the CI config so")
        ),
        ActionItem("Me", "Book a room", None, Evidence(0, "I'll book a room")),
    ]
    gold = [("a1", "I'll change the CI config so integration tests run one at a time")]
    matched = match_by_quote(items, gold)
    assert [m.matches for m in matched] == [("a1",), ()]
    assert matched[0].text == "Them (Speaker 3) — Change CI (today)"


def test_a_first_name_two_people_share_names_neither_owner() -> None:
    from minutes.evals.quote_match import GoldItem, owner_is

    people = ("Me", "Rafael Souza", "Rafael Lima", "Ana")
    souza = GoldItem("a1", "q", "Rafael Souza", False, people)
    assert not owner_is("Rafael", souza)
    assert owner_is("Rafael Souza", souza)
    assert not owner_is("Rafael Lima", souza)
    # Without the meeting's people, the first name alone still counts.
    assert owner_is("Rafael", GoldItem("a1", "q", "Rafael Souza", False))
