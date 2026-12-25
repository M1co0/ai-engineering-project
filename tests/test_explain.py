"""Tests for the Day 13 explanations: BM25 retrieval, grounded citations, committed corpus."""

from __future__ import annotations

from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.explain.rag import (
    NO_ANSWER,
    Answer,
    Bm25Index,
    Chunk,
    Quote,
    answer_question,
    build_corpus,
    check_grounding,
    load_corpus,
    load_questions,
    render_report,
    run_samples,
    sample_summary,
    split_sentences,
    tokenize,
)

ROOT = Path(__file__).parent.parent
REPORT_PATH = ROOT / "reports" / "explain.md"


def make_chunk(
    chunk_id: str,
    label: str,
    text: str,
    *,
    url: str = "https://example.invalid/doc",
    source_kind: str = "statute",
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        label=label,
        source_id=chunk_id.split("-s")[0],
        source_kind=source_kind,
        title="Test document",
        locator=label,
        url=url,
        text=text,
    )


@pytest.fixture
def small_chunks() -> list[Chunk]:
    return [
        make_chunk(
            "ra7581-s5",
            "RA 7581, Sec. 5",
            "Section 5. Illegal Acts. 1. Hoarding, which is the undue accumulation by a person "
            "of any basic necessity beyond normal inventory levels. 2. Profiteering, which is "
            "the sale of any basic necessity at a price grossly in excess of its true worth.",
        ),
        make_chunk(
            "da-2026-05-19",
            "DA advisory, 2026-05-19",
            "The Department of Agriculture set a suggested retail price of P53 per kilo for "
            "local rice. The DA says this is a guide for consumers.",
            source_kind="da_advisory",
        ),
        make_chunk(
            "dti-srp-2026-05-11-canned_sardines",
            "DTI SRP 2026-05-11 (open), Canned Sardines in Tomato Sauce",
            "DTI Suggested Retail Prices effective 11 May 2026 for Canned Sardines. "
            "Atami Regular Lid 155g: P22.50. Mikado Regular Lid 155g: P22.50.",
            source_kind="dti_srp_bulletin",
        ),
    ]


# --------------------------------------------------------------------------- #
# Tokenizer and sentences
# --------------------------------------------------------------------------- #
def test_tokenize_stems_and_drops_stopwords() -> None:
    assert tokenize("Penalties for violating price ceilings") == [
        "penalty",
        "violat",
        "pric",
        "ceiling",
    ]
    assert tokenize("the Price Act") == ["pric", "act"]


def test_split_sentences_keeps_a_statute_heading_with_the_next_sentence() -> None:
    sentences = split_sentences(
        "Section 16. Penalty for Violation of Price Ceilings. Any person who violates "
        "Section 6 or 7 of this Act shall pay a fine. The end."
    )
    assert len(sentences) == 2
    assert sentences[0].startswith(
        "Section 16. Penalty for Violation of Price Ceilings. Any person"
    )
    assert sentences[1] == "The end."


def test_split_sentences_keeps_decimals_and_price_items_apart() -> None:
    sentences = split_sentences(
        "Atami Regular Lid 155g: P22.50. Mikado Regular Lid 155g: P22.50. The end."
    )
    assert sentences == [
        "Atami Regular Lid 155g: P22.50.",
        "Mikado Regular Lid 155g: P22.50.",
        "The end.",
    ]


# --------------------------------------------------------------------------- #
# Retrieval and answers
# --------------------------------------------------------------------------- #
def test_bm25_ranks_the_matching_chunk_first(small_chunks: list[Chunk]) -> None:
    index = Bm25Index(small_chunks)
    hits = index.search("Atami Regular Lid 155g")
    assert [hit.chunk.chunk_id for hit in hits] == ["dti-srp-2026-05-11-canned_sardines"]
    assert hits[0].score > 0
    priced = index.search("price")
    assert len(priced) == 3
    assert [hit.score for hit in priced] == sorted((hit.score for hit in priced), reverse=True)
    assert index.search("capital of France") == []


def test_answer_quotes_a_sentence_and_cites_its_chunk(small_chunks: list[Chunk]) -> None:
    index = Bm25Index(small_chunks)
    answer = answer_question(index, "What did the DA say about the SRP for local rice?")

    assert not answer.refused
    assert answer.quotes[0].chunk_id == "da-2026-05-19"
    assert "[DA advisory, 2026-05-19]" in answer.text
    assert "P53 per kilo" in answer.text
    check = check_grounding(answer, {chunk.label: chunk for chunk in small_chunks})
    assert check.problems == ()
    assert check.grounded == check.total == 1
    assert check.share == 1.0


def test_definition_question_picks_the_definition_sentence_only(
    small_chunks: list[Chunk],
) -> None:
    index = Bm25Index(small_chunks)
    answer = answer_question(index, "What is hoarding?")

    assert len(answer.quotes) == 1
    assert answer.quotes[0].chunk_id == "ra7581-s5"
    assert answer.quotes[0].sentence.startswith("Hoarding, which is the undue accumulation")


def test_unknown_question_is_refused(small_chunks: list[Chunk]) -> None:
    index = Bm25Index(small_chunks)
    answer = answer_question(index, "What is the capital of France?")

    assert answer.refused
    assert answer.text == NO_ANSWER
    check = check_grounding(answer, {chunk.label: chunk for chunk in small_chunks})
    assert check.total == 0
    assert check.problems == ()


def test_grounding_check_catches_a_tampered_quote_and_unknown_marker(
    small_chunks: list[Chunk],
) -> None:
    by_label = {chunk.label: chunk for chunk in small_chunks}
    forged = Answer(
        question="What is hoarding?",
        quotes=(
            Quote(
                chunk_id="ra7581-s5",
                label="RA 7581, Sec. 5",
                locator="Sec. 5",
                url="https://example.invalid/doc",
                sentence="Hoarding is allowed under the Price Act.",
            ),
            Quote(
                chunk_id="missing",
                label="RA 7581, Sec. 99",
                locator="Sec. 99",
                url="https://example.invalid/doc",
                sentence="A made-up sentence.",
            ),
        ),
    )

    check = check_grounding(forged, by_label)

    assert check.total == 2
    assert check.grounded == 0
    messages = " ".join(check.problems)
    assert "sentence is not in the source chunk" in messages
    assert "label is not in the corpus" in messages
    assert "citation marker does not resolve" in messages


# --------------------------------------------------------------------------- #
# Committed corpus, questions and report
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def committed_chunks() -> list[Chunk]:
    return load_corpus(get_settings().rag_corpus_path)


def test_committed_corpus_has_statute_advisories_and_bulletins(
    committed_chunks: list[Chunk],
) -> None:
    kinds = [chunk.source_kind for chunk in committed_chunks]
    assert kinds.count("statute") == 24
    assert kinds.count("da_advisory") == 4
    assert kinds.count("dti_srp_bulletin") == 81
    assert len(committed_chunks) == 109
    assert len({chunk.source_id for chunk in committed_chunks}) == 8
    assert len({chunk.chunk_id for chunk in committed_chunks}) == len(committed_chunks)
    assert len({chunk.label for chunk in committed_chunks}) == len(committed_chunks)
    assert all(chunk.text and chunk.url for chunk in committed_chunks)


def test_committed_questions_all_get_grounded_answers_with_the_expected_citation(
    committed_chunks: list[Chunk],
) -> None:
    questions = load_questions(get_settings().rag_questions_path)
    assert len(questions) == 10
    known_ids = {chunk.chunk_id for chunk in committed_chunks}
    assert all(sample.expected_chunk in known_ids for sample in questions)

    results = run_samples(committed_chunks, questions)
    summary = sample_summary(results)

    assert summary["questions"] == 10
    assert summary["answered"] == 10
    assert summary["expected"] == 10
    assert summary["grounded"] == 100.0
    assert all(result.grounded for result in results)
    assert all(result.cites_expected for result in results)
    assert all(not result.check.problems for result in results)


def test_committed_report_matches_the_answers(committed_chunks: list[Chunk]) -> None:
    questions = load_questions(get_settings().rag_questions_path)
    rendered = render_report(committed_chunks, run_samples(committed_chunks, questions))
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_volatile(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith("Generated:") and line.strip()
        ]

    assert without_volatile(committed) == without_volatile(rendered)


def test_committed_corpus_matches_a_rebuild_when_sources_are_cached(
    committed_chunks: list[Chunk],
) -> None:
    settings = get_settings()
    if not settings.rag_cache_dir.is_dir():
        pytest.skip("raw RAG sources are not cached; run python -m palengke.explain.rag build")
    try:
        rebuilt = build_corpus(settings, fetch=False)
    except ValueError as exc:
        pytest.skip(f"raw RAG sources are incomplete: {exc}")
    assert rebuilt == committed_chunks


def test_load_corpus_reports_a_missing_file(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    with pytest.raises(ValueError, match="no corpus"):
        load_corpus(settings.rag_corpus_path)
