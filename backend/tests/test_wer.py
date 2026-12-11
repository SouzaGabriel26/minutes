import pytest

from minutes.evals.wer import WordErrors, word_errors


def test_identical_text_has_no_errors() -> None:
    assert word_errors("a b c", "a b c") == WordErrors(3)


def test_case_accents_and_punctuation_do_not_count() -> None:
    assert word_errors("Fechado, então: lançamos!", "fechado entao lancamos").wer == 0


def test_counts_each_kind_of_error() -> None:
    e = word_errors("we ship on friday", "we ship it on monday")
    assert (e.substitutions, e.deletions, e.insertions) == (1, 0, 1)
    assert e.wer == pytest.approx(2 / 4)
    assert word_errors("one two three", "one three") == WordErrors(3, deletions=1)


def test_nothing_said() -> None:
    assert word_errors("", "").wer == 0
    assert word_errors("", "hello").wer == 1


def test_errors_add_up_across_channels() -> None:
    total = WordErrors(10, 1, 0, 0) + WordErrors(30, 0, 2, 1)
    assert total == WordErrors(40, 1, 2, 1)
    assert total.wer == pytest.approx(4 / 40)
