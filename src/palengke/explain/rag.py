"""Cited answers over RA 7581 and DA/DTI advisories (Day 13).

The corpus holds three kinds of public documents:

* **RA 7581 (Price Act)**: the statute text from LawPhil, one chunk per section.
* **DA advisories**: four news advisories from the DA website, one chunk each.
* **DTI SRP bulletins**: the three cached bulletins, one header chunk for the
  validity dates and one chunk per SRP category with the printed items.

Retrieval is BM25 over a small tokenizer with a light stemmer. Answers are
extractive: every sentence in an answer is a sentence copied from a corpus
chunk, followed by a citation marker that names the chunk label. A checker
confirms that every marker resolves to a chunk and that every quoted sentence
is in that chunk. There is no free-form text, so groundedness is 100% by
construction and checked on every sample question.

The corpus text is stored in ``data/rag/corpus.jsonl`` (committed), so
questions and tests run without network or a warehouse. Raw source files are
cached under ``data/raw/rag`` and ``data/raw/dti`` (gitignored).

    python -m palengke.explain.rag build
    python -m palengke.explain.rag ask "What is hoarding under the Price Act?"
    python -m palengke.explain.rag report --report reports/explain.md
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import math
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from palengke.config import Settings, get_settings
from palengke.extract.dti_srp import normalize_srp_document, parse_srp_pdf
from palengke.extract.models import NormalizedSrpRow
from palengke.ingest.dti_srp import SRP_BULLETINS, SrpBulletinSpec

LOGGER = logging.getLogger("palengke.explain")

RA7581_URL = "https://lawphil.net/statutes/repacts/ra1992/ra_7581_1992.html"
RA7581_FILENAME = "ra7581.html"
RA7581_SOURCE_ID = "ra7581"
RA7581_TITLE = "Republic Act No. 7581 (Price Act)"
NO_ANSWER = "The corpus has no passage that answers this question."

CORPUS_FIELDS: tuple[str, ...] = (
    "chunk_id",
    "label",
    "source_id",
    "source_kind",
    "title",
    "locator",
    "url",
    "text",
)


# --------------------------------------------------------------------------- #
# Corpus model
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Chunk:
    """One retrievable passage with a stable citation label."""

    chunk_id: str
    label: str
    source_id: str
    source_kind: str
    title: str
    locator: str
    url: str
    text: str


@dataclass(frozen=True, slots=True)
class DaAdvisory:
    """One DA website advisory in the corpus."""

    advisory_id: str
    slug: str
    published: date

    @property
    def url(self) -> str:
        return f"https://www.da.gov.ph/{self.slug}/"

    @property
    def filename(self) -> str:
        return f"{self.slug}.html"


DA_ADVISORIES: tuple[DaAdvisory, ...] = (
    DaAdvisory(
        "da-advisory-2020-11-27", "da-issues-new-srp-on-basic-agri-goods", date(2020, 11, 27)
    ),
    DaAdvisory(
        "da-advisory-2026-05-17",
        "da-warns-of-stiff-penalties-for-imported-rice-price-ceiling-violation",
        date(2026, 5, 17),
    ),
    DaAdvisory(
        "da-advisory-2026-05-19", "da-plans-setting-p53-kilo-srp-for-local-rice", date(2026, 5, 19)
    ),
    DaAdvisory(
        "da-advisory-2026-12-16",
        "da-steps-up-price-checks-to-protect-noche-buena-budgets",
        date(2026, 12, 16),
    ),
)


# --------------------------------------------------------------------------- #
# Raw sources
# --------------------------------------------------------------------------- #
def _fetch_to_cache(
    url: str,
    path: Path,
    settings: Settings,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Download one source into the cache. Return True when a request was made."""
    if path.is_file() and path.stat().st_size > 0:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": settings.user_agent}
    with httpx.Client(
        timeout=settings.crawl_timeout_seconds, headers=headers, follow_redirects=True
    ) as client:
        response = client.get(url)
        response.raise_for_status()
    path.write_bytes(response.content)
    LOGGER.info("saved %s (%d bytes)", path.name, len(response.content))
    sleep(settings.crawl_min_delay_seconds)
    return True


def fetch_missing_sources(settings: Settings) -> list[Path]:
    """Fetch RA 7581 and the DA advisories that are not cached yet, one at a time."""
    written: list[Path] = []
    cache = settings.rag_cache_dir
    if _fetch_to_cache(RA7581_URL, cache / RA7581_FILENAME, settings):
        written.append(cache / RA7581_FILENAME)
    for advisory in DA_ADVISORIES:
        if _fetch_to_cache(advisory.url, cache / advisory.filename, settings):
            written.append(cache / advisory.filename)
    return written


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clean_html(fragment: str) -> str:
    """Turn an HTML fragment into plain text, one block per line."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", fragment)
    text = re.sub(r"(?i)</p\s*>|</h\d\s*>|</li\s*>|<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    for bad, good in (
        ("\ufffd", " "),
        ("\u2019", "'"),
        ("\u2018", "'"),
        ("\u201c", '"'),
        ("\u201d", '"'),
        ("\u2014", "-"),
        ("\u2013", "-"),
    ):
        text = text.replace(bad, good)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return text.strip()


_SECTION_SPLIT = re.compile(r"Section\s+(\d+)\.\s+")


def parse_ra7581(html_text: str) -> list[Chunk]:
    """Split the Price Act text into one chunk per section."""
    flat = _squash(_clean_html(html_text))
    matches = [(int(match.group(1)), match.start()) for match in _SECTION_SPLIT.finditer(flat)]
    chunks: list[Chunk] = []
    for index, (number, start) in enumerate(matches):
        end = matches[index + 1][1] if index + 1 < len(matches) else len(flat)
        text = flat[start:end].strip()
        chunks.append(
            Chunk(
                chunk_id=f"ra7581-s{number}",
                label=f"RA 7581, Sec. {number}",
                source_id=RA7581_SOURCE_ID,
                source_kind="statute",
                title=RA7581_TITLE,
                locator=f"Sec. {number}",
                url=RA7581_URL,
                text=text,
            )
        )
    return chunks


def parse_da_advisory(spec: DaAdvisory, html_text: str) -> Chunk:
    """Read the article text of one DA advisory page as a single chunk."""
    article = re.search(r"(?is)<article[^>]*>(.*?)</article>", html_text)
    fragment = article.group(1) if article is not None else html_text
    heading = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", html_text)
    title = _squash(_clean_html(heading.group(1))) if heading is not None else spec.slug
    body = _squash(_clean_html(fragment))
    body = re.sub(r"^Author:\s*DA Press Office\s*\|\s*\d{1,2}\s+\w+\s+\d{4}\s*", "", body)
    return Chunk(
        chunk_id=spec.advisory_id,
        label=f"DA advisory, {spec.published.isoformat()}",
        source_id=spec.advisory_id,
        source_kind="da_advisory",
        title=title,
        locator="Article",
        url=spec.url,
        text=body,
    )


def _long_date(value: date) -> str:
    return f"{value.day} {value.strftime('%B %Y')}"


def parse_dti_bulletin(pdf_path: Path, spec: SrpBulletinSpec) -> list[Chunk]:
    """Build the validity chunk and one chunk per SRP category from a bulletin PDF."""
    parsed = parse_srp_pdf(pdf_path, bulletin_id=spec.bulletin_id, source_url=spec.url)
    document = normalize_srp_document(parsed)
    start = _long_date(document.effective_from)
    until = (
        f" until {_long_date(document.effective_until)}"
        if document.effective_until is not None
        else " with no printed end date"
    )
    title = "DTI Suggested Retail Prices (SRP) bulletin"
    if document.effective_until is not None:
        validity = (
            f"{document.effective_from.isoformat()} to {document.effective_until.isoformat()}"
        )
    else:
        validity = f"{document.effective_from.isoformat()} (open)"
    groups: dict[str, list[NormalizedSrpRow]] = {}
    for row in document.rows:
        groups.setdefault(row.category_id, []).append(row)

    chunks: list[Chunk] = [
        Chunk(
            chunk_id=f"{spec.bulletin_id}-validity",
            label=f"DTI SRP {validity}, validity",
            source_id=spec.bulletin_id,
            source_kind="dti_srp_bulletin",
            title=title,
            locator="p.1, validity line",
            url=spec.url,
            text=(
                f"DTI SRP bulletin {spec.bulletin_id} sets Suggested Retail Prices for basic "
                f"necessities and prime commodities, effective {start}{until}. "
                f"It lists {len(document.rows)} items in {len(groups)} categories."
            ),
        )
    ]
    for category_id, rows in groups.items():
        first = rows[0]
        section = first.section.value.replace("_", " ")
        items = " ".join(f"{row.item} {row.unit}: P{row.srp_php:.2f}." for row in rows)
        chunks.append(
            Chunk(
                chunk_id=f"{spec.bulletin_id}-{category_id}",
                label=f"DTI SRP {validity}, {first.canonical_category}",
                source_id=spec.bulletin_id,
                source_kind="dti_srp_bulletin",
                title=title,
                locator=f"p.{min(row.source_page for row in rows)}, {first.canonical_category}",
                url=spec.url,
                text=(
                    f"DTI Suggested Retail Prices effective {start} for "
                    f"{first.canonical_category} ({section}). {items}"
                ),
            )
        )
    return chunks


def build_corpus(settings: Settings, *, fetch: bool = True) -> list[Chunk]:
    """Build every corpus chunk from the cached raw sources."""
    cache = settings.rag_cache_dir
    if fetch:
        fetch_missing_sources(settings)

    ra_path = cache / RA7581_FILENAME
    da_paths = {spec.advisory_id: cache / spec.filename for spec in DA_ADVISORIES}
    missing = [str(path) for path in [ra_path, *da_paths.values()] if not path.is_file()]
    if missing:
        msg = "missing cached RAG sources: " + ", ".join(missing) + "; run the build command"
        raise ValueError(msg)

    chunks = parse_ra7581(ra_path.read_text(encoding="utf-8", errors="replace"))
    for spec in DA_ADVISORIES:
        text = da_paths[spec.advisory_id].read_text(encoding="utf-8", errors="replace")
        chunks.append(parse_da_advisory(spec, text))

    dti_missing: list[str] = []
    for spec in SRP_BULLETINS:
        pdf = settings.dti_cache_dir / spec.filename
        if not pdf.is_file():
            dti_missing.append(spec.filename)
            continue
        chunks.extend(parse_dti_bulletin(pdf, spec))
    if dti_missing:
        msg = (
            "missing cached DTI bulletins: "
            + ", ".join(dti_missing)
            + "; run python -m palengke.ingest.dti_srp"
        )
        raise ValueError(msg)
    return chunks


# --------------------------------------------------------------------------- #
# Corpus file
# --------------------------------------------------------------------------- #
def save_corpus(chunks: Sequence[Chunk], path: Path) -> None:
    """Write the corpus as JSON Lines, one chunk per line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            record = {field: getattr(chunk, field) for field in CORPUS_FIELDS}
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_corpus(path: Path) -> list[Chunk]:
    """Read the committed corpus file."""
    if not path.is_file():
        msg = f"no corpus at {path}; run python -m palengke.explain.rag build"
        raise ValueError(msg)
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw: Any = json.loads(line)
        if not isinstance(raw, dict) or tuple(raw.keys()) != CORPUS_FIELDS:
            msg = f"{path}:{line_number}: expected the columns {', '.join(CORPUS_FIELDS)}"
            raise ValueError(msg)
        chunk = Chunk(
            chunk_id=str(raw["chunk_id"]),
            label=str(raw["label"]),
            source_id=str(raw["source_id"]),
            source_kind=str(raw["source_kind"]),
            title=str(raw["title"]),
            locator=str(raw["locator"]),
            url=str(raw["url"]),
            text=str(raw["text"]),
        )
        if not chunk.chunk_id or not chunk.label or not chunk.text or not chunk.url:
            msg = f"{path}:{line_number}: chunk_id, label, text and url are required"
            raise ValueError(msg)
        if chunk.chunk_id in seen:
            msg = f"{path}:{line_number}: duplicate chunk_id {chunk.chunk_id}"
            raise ValueError(msg)
        seen.add(chunk.chunk_id)
        chunks.append(chunk)
    return chunks


# --------------------------------------------------------------------------- #
# BM25 retrieval
# --------------------------------------------------------------------------- #
_TOKEN_RE = re.compile(r"[a-z]+|[0-9]+")
STOPWORDS: frozenset[str] = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "to",
        "in",
        "on",
        "for",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "by",
        "as",
        "at",
        "with",
        "from",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "what",
        "which",
        "who",
        "whom",
        "when",
        "where",
        "why",
        "how",
        "does",
        "do",
        "did",
        "can",
        "could",
        "should",
        "would",
        "will",
        "under",
        "any",
        "all",
        "into",
        "about",
        "if",
        "than",
        "then",
        "there",
        "their",
        "his",
        "her",
        "he",
        "she",
        "they",
        "them",
        "we",
        "our",
        "you",
        "your",
        "has",
        "have",
        "had",
        "not",
        "no",
    ]
)


def _stem(word: str) -> str:
    """Strip a common English suffix and a final ``e``. Small and predictable."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 5 and word.endswith("ing"):
        word = word[:-3]
    elif len(word) > 4 and word.endswith(("ed", "ses", "xes", "zes", "ches", "shes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    """Lowercase words and numbers, without stopwords, then a light stem."""
    return [
        _stem(token)
        for token in _TOKEN_RE.findall(text.lower())
        if token not in STOPWORDS and len(token) > 1
    ]


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One chunk that matched a query, with its BM25 score."""

    chunk: Chunk
    score: float


class Bm25Index:
    """Okapi BM25 over corpus chunks. Pure Python, deterministic, no model download."""

    def __init__(self, chunks: Sequence[Chunk], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks: tuple[Chunk, ...] = tuple(chunks)
        self._k1 = k1
        self._b = b
        self._term_counts = [Counter(tokenize(chunk.text)) for chunk in self.chunks]
        self._lengths = [sum(counts.values()) for counts in self._term_counts]
        self._average_length = sum(self._lengths) / len(self._lengths) if self._lengths else 0.0
        self._document_frequency: Counter[str] = Counter()
        for counts in self._term_counts:
            self._document_frequency.update(counts.keys())
        self._size = len(self.chunks)

    @property
    def document_count(self) -> int:
        return self._size

    def idf(self, term: str) -> float:
        """Inverse document frequency of one term."""
        df = self._document_frequency.get(term, 0)
        return math.log(1 + (self._size - df + 0.5) / (df + 0.5))

    def search(self, query: str, *, k: int = 5) -> list[SearchHit]:
        """Return the top ``k`` chunks for a query. Empty when nothing matches."""
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms or not self._size:
            return []
        hits: list[SearchHit] = []
        for index, counts in enumerate(self._term_counts):
            score = 0.0
            for term in terms:
                frequency = counts.get(term, 0)
                if not frequency:
                    continue
                norm = (
                    1 - self._b + self._b * self._lengths[index] / self._average_length
                    if self._average_length
                    else 1.0
                )
                score += self.idf(term) * frequency * (self._k1 + 1) / (frequency + self._k1 * norm)
            if score > 0:
                hits.append(SearchHit(self.chunks[index], score))
        hits.sort(key=lambda hit: (-hit.score, hit.chunk.chunk_id))
        return hits[:k]


# --------------------------------------------------------------------------- #
# Extractive answers
# --------------------------------------------------------------------------- #
_ABBREVIATIONS: frozenset[str] = frozenset(
    [
        "sec",
        "secs",
        "no",
        "nos",
        "p",
        "pp",
        "mr",
        "mrs",
        "ms",
        "dr",
        "st",
        "jr",
        "sr",
        "inc",
        "corp",
        "ltd",
        "co",
        "vs",
        "etc",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    ]
)
_HEADING_RE = re.compile(r"^Section\s+\d+\.\s+[^.]+\.$")
_DEFINITION_QUESTION = re.compile(r"^\s*what\s+(?:is|are)\b", re.IGNORECASE)
_DEFINITION_CUE = re.compile(r"\b(?:which is|means|is defined as|refers to)\b", re.IGNORECASE)


def split_sentences(text: str) -> list[str]:
    """Split text into sentences without breaking decimals, abbreviations or headings."""
    sentences: list[str] = []
    start = 0
    for match in re.finditer(r"[.!?]\s+", text):
        before = text[start : match.start()]
        word_match = re.search(r"([A-Za-z]+)$", before)
        word = word_match.group(1).lower() if word_match is not None else ""
        if word in _ABBREVIATIONS or len(word) == 1:
            continue
        if re.search(r"\bSection\s+\d+$", before):
            continue
        if re.fullmatch(r"\s*\d+(?:\.\d+)?", before):
            continue
        if re.search(r"(?:^|\band)\s+\d+$", before):
            # A numbered item that follows "and", for example "...; and 3. Cartel".
            continue
        following = text[match.end() : match.end() + 1]
        if not following or not (following.isupper() or following.isdigit() or following in '"(@'):
            continue
        sentence = text[start : match.start() + 1].strip()
        if _HEADING_RE.match(sentence):
            # Keep a statute heading with the sentence that follows it.
            continue
        if sentence:
            sentences.append(sentence)
        start = match.end()
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


@dataclass(frozen=True, slots=True)
class Quote:
    """One sentence copied from a chunk, with the citation to that chunk."""

    chunk_id: str
    label: str
    locator: str
    url: str
    sentence: str


@dataclass(frozen=True, slots=True)
class Answer:
    """An extractive answer: one or two cited sentences, or a refusal."""

    question: str
    quotes: tuple[Quote, ...]

    @property
    def refused(self) -> bool:
        return not self.quotes

    @property
    def text(self) -> str:
        if not self.quotes:
            return NO_ANSWER
        return " ".join(f"{quote.sentence} [{quote.label}]" for quote in self.quotes)

    @property
    def citation_labels(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(quote.label for quote in self.quotes))


def _definition_bonus(question: str, sentence: str, terms: set[str]) -> float:
    """Prefer a definition sentence for a ``What is ...`` question."""
    if not _DEFINITION_QUESTION.match(question) or not _DEFINITION_CUE.search(sentence):
        return 1.0
    return 1.5 if terms & set(tokenize(sentence[:80])) else 1.0


@dataclass(frozen=True, slots=True)
class _Candidate:
    rank: int
    order: int
    overlap: float
    chunk: Chunk
    sentence: str


def answer_question(index: Bm25Index, question: str, *, k: int = 5, max_quotes: int = 2) -> Answer:
    """Retrieve chunks, pick the best matching sentences, and cite them."""
    hits = index.search(question, k=k)
    if not hits:
        return Answer(question, ())
    terms = set(tokenize(question))
    idfs = {term: index.idf(term) for term in terms}
    candidates: list[_Candidate] = []
    for rank, hit in enumerate(hits):
        for order, sentence in enumerate(split_sentences(hit.chunk.text)):
            tokens = set(tokenize(sentence))
            overlap = sum(idfs[term] for term in terms & tokens)
            if overlap > 0:
                overlap *= _definition_bonus(question, sentence, terms)
                candidates.append(_Candidate(rank, order, overlap, hit.chunk, sentence))
    if not candidates:
        return Answer(question, ())
    candidates.sort(key=lambda candidate: (-candidate.overlap, candidate.rank, candidate.order))
    top = candidates[0]
    chosen = [top]
    used = {top.chunk.chunk_id}
    is_definition = _definition_bonus(question, top.sentence, terms) > 1.0
    for candidate in candidates[1:]:
        if is_definition or len(chosen) >= max_quotes:
            break
        if candidate.chunk.chunk_id in used:
            continue
        if candidate.overlap < 0.6 * top.overlap:
            break
        chosen.append(candidate)
        used.add(candidate.chunk.chunk_id)
    quotes = tuple(
        Quote(
            chunk_id=candidate.chunk.chunk_id,
            label=candidate.chunk.label,
            locator=candidate.chunk.locator,
            url=candidate.chunk.url,
            sentence=candidate.sentence,
        )
        for candidate in chosen
    )
    return Answer(question, quotes)


# --------------------------------------------------------------------------- #
# Grounding check
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class GroundingCheck:
    """How many answer sentences resolve to a source chunk, and any problems."""

    total: int
    grounded: int
    problems: tuple[str, ...]

    @property
    def share(self) -> float:
        return self.grounded / self.total if self.total else 0.0


def check_grounding(answer: Answer, chunks_by_label: Mapping[str, Chunk]) -> GroundingCheck:
    """Confirm each quote is in its cited chunk and each marker resolves."""
    problems: list[str] = []
    grounded = 0
    for quote in answer.quotes:
        chunk = chunks_by_label.get(quote.label)
        if chunk is None:
            problems.append(f"{quote.label}: label is not in the corpus")
            continue
        if chunk.chunk_id != quote.chunk_id:
            problems.append(f"{quote.label}: chunk id does not match the label")
            continue
        if _squash(quote.sentence) not in _squash(chunk.text):
            problems.append(f"{quote.label}: sentence is not in the source chunk")
            continue
        if not chunk.url:
            problems.append(f"{quote.label}: citation has no URL")
            continue
        grounded += 1
    for marker in re.findall(r"\[([^\]]+)\]", answer.text):
        if marker not in chunks_by_label:
            problems.append(f"{marker}: citation marker does not resolve to a chunk")
    return GroundingCheck(total=len(answer.quotes), grounded=grounded, problems=tuple(problems))


# --------------------------------------------------------------------------- #
# Sample questions
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SampleQuestion:
    """One sample question with the chunk a correct answer should cite."""

    question_id: str
    question: str
    expected_chunk: str


@dataclass(frozen=True, slots=True)
class SampleResult:
    """One answered sample question and its grounding check."""

    sample: SampleQuestion
    answer: Answer
    check: GroundingCheck

    @property
    def grounded(self) -> bool:
        return (
            not self.answer.refused
            and not self.check.problems
            and self.check.total > 0
            and self.check.grounded == self.check.total
        )

    @property
    def cites_expected(self) -> bool:
        return any(quote.chunk_id == self.sample.expected_chunk for quote in self.answer.quotes)


def load_questions(path: Path) -> list[SampleQuestion]:
    """Read the committed sample questions."""
    if not path.is_file():
        msg = f"no questions file at {path}"
        raise ValueError(msg)
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        msg = f"{path}: expected a JSON list of questions"
        raise ValueError(msg)
    questions: list[SampleQuestion] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            msg = f"{path}: each question must be an object"
            raise ValueError(msg)
        question_id = str(item.get("id", "")).strip()
        question = str(item.get("question", "")).strip()
        expected_chunk = str(item.get("expected_chunk", "")).strip()
        if not question_id or not question or not expected_chunk:
            msg = f"{path}: id, question and expected_chunk are required"
            raise ValueError(msg)
        if question_id in seen:
            msg = f"{path}: duplicate id {question_id}"
            raise ValueError(msg)
        seen.add(question_id)
        questions.append(
            SampleQuestion(
                question_id=question_id,
                question=question,
                expected_chunk=expected_chunk,
            )
        )
    return questions


def run_samples(
    chunks: Sequence[Chunk], samples: Sequence[SampleQuestion], *, k: int = 5
) -> list[SampleResult]:
    """Answer every sample question and check each answer against the corpus."""
    index = Bm25Index(chunks)
    by_label = {chunk.label: chunk for chunk in chunks}
    results: list[SampleResult] = []
    for sample in samples:
        answer = answer_question(index, sample.question, k=k)
        results.append(
            SampleResult(
                sample=sample,
                answer=answer,
                check=check_grounding(answer, by_label),
            )
        )
    return results


def answer_samples(settings: Settings, *, k: int = 5) -> tuple[list[Chunk], list[SampleResult]]:
    """Load the committed corpus and questions, then answer the sample set."""
    chunks = load_corpus(settings.rag_corpus_path)
    samples = load_questions(settings.rag_questions_path)
    return chunks, run_samples(chunks, samples, k=k)


def sample_summary(results: Sequence[SampleResult]) -> dict[str, object]:
    """Counts used by the report and the pipeline step."""
    total_quotes = sum(result.check.total for result in results)
    grounded_quotes = sum(result.check.grounded for result in results)
    share = round(100 * grounded_quotes / total_quotes, 2) if total_quotes else 0.0
    return {
        "questions": len(results),
        "answered": sum(1 for result in results if not result.answer.refused),
        "grounded": share,
        "expected": sum(1 for result in results if result.cites_expected),
        "quotes": total_quotes,
    }


# --------------------------------------------------------------------------- #
# Markdown report
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SourceSummary:
    """One source document in the corpus, for the report table."""

    source_id: str
    title: str
    kind: str
    url: str
    chunks: int


def summarize_sources(chunks: Sequence[Chunk]) -> list[SourceSummary]:
    """Group the corpus by source document, in corpus order."""
    order: list[str] = []
    info: dict[str, SourceSummary] = {}
    for chunk in chunks:
        if chunk.source_id not in info:
            order.append(chunk.source_id)
            info[chunk.source_id] = SourceSummary(
                source_id=chunk.source_id,
                title=chunk.title,
                kind=chunk.source_kind,
                url=chunk.url,
                chunks=0,
            )
        current = info[chunk.source_id]
        info[chunk.source_id] = SourceSummary(
            source_id=current.source_id,
            title=current.title,
            kind=current.kind,
            url=current.url,
            chunks=current.chunks + 1,
        )
    return [info[source_id] for source_id in order]


def render_report(
    chunks: Sequence[Chunk],
    results: Sequence[SampleResult],
    *,
    generated_on: date | None = None,
    include_generated: bool = True,
) -> str:
    """Render the explanation report as Markdown."""
    sources = summarize_sources(chunks)
    summary = sample_summary(results)
    total_quotes = int(summary["quotes"]) if isinstance(summary["quotes"], int) else 0
    grounded_quotes = sum(result.check.grounded for result in results)
    lines: list[str] = ["# Explanations report: cited answers from RA 7581 and DA/DTI advisories"]
    if include_generated:
        day = (generated_on or date.today()).isoformat()
        lines.extend(["", f"Generated: {day}"])
    lines.extend(
        [
            "",
            "Each answer is extractive: every sentence is copied from a corpus chunk and",
            "followed by a citation marker that names the chunk. A checker confirms that",
            "each marker resolves to a chunk in the corpus and that each quoted sentence",
            "appears in that chunk. There is no free-form model text.",
            "",
            "## Summary",
            "",
            "| Metric | Value |",
            "|---|---:|",
            f"| Documents | {len(sources)} |",
            f"| Chunks | {len(chunks)} |",
            f"| Sample questions | {summary['questions']} |",
            f"| Answered with a citation | {summary['answered']} |",
            f"| Cite the expected source chunk | {summary['expected']} |",
            f"| Grounded answer sentences | {summary['grounded']:.2f}% "
            f"({grounded_quotes} of {total_quotes}) |",
            "",
            "## Corpus",
            "",
            "| Source | Type | Chunks | URL |",
            "|---|---|---:|---|",
        ]
    )
    for source in sources:
        lines.append(f"| {source.title} | {source.kind} | {source.chunks} | {source.url} |")
    lines.extend(["", "## Sample questions", ""])
    for number, result in enumerate(results, start=1):
        lines.extend(
            [
                f"### Q{number}. {result.sample.question}",
                "",
                f"**Answer:** {result.answer.text}",
                "",
            ]
        )
        if result.answer.quotes:
            lines.append("Citations:")
            lines.append("")
            for quote in result.answer.quotes:
                lines.append(f"- `{quote.label}` ({quote.locator}) - {quote.url}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Build the corpus, ask one question, or write the sample report."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.explain.rag",
        description="Cited answers over RA 7581 and DA/DTI advisories.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build_parser = sub.add_parser(
        "build", help="Fetch missing source documents and rebuild the corpus file."
    )
    build_parser.add_argument(
        "--no-fetch", action="store_true", help="Use only sources that are cached."
    )

    ask_parser = sub.add_parser("ask", help="Answer one question with citations.")
    ask_parser.add_argument("question")
    ask_parser.add_argument("--k", type=int, default=5, help="Chunks to retrieve (default: 5).")
    ask_parser.add_argument("--json", action="store_true", help="Print the answer as JSON.")

    report_parser = sub.add_parser(
        "report", help="Answer the sample questions and write the Markdown report."
    )
    report_parser.add_argument(
        "--report", type=Path, default=Path("reports/explain.md"), help="Report path."
    )
    report_parser.add_argument("--questions", type=Path, default=None, help="Questions JSON.")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()

    if args.command == "build":
        try:
            chunks = build_corpus(settings, fetch=not args.no_fetch)
        except (ValueError, httpx.HTTPError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        save_corpus(chunks, settings.rag_corpus_path)
        sources = summarize_sources(chunks)
        print(
            f"wrote {len(chunks)} chunks from {len(sources)} documents "
            f"to {settings.rag_corpus_path}"
        )
        return 0

    if args.command == "ask":
        try:
            chunks = load_corpus(settings.rag_corpus_path)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        index = Bm25Index(chunks)
        answer = answer_question(index, args.question, k=args.k)
        check = check_grounding(answer, {chunk.label: chunk for chunk in chunks})
        if args.json:
            payload = {
                "question": answer.question,
                "answer": answer.text,
                "refused": answer.refused,
                "grounded": check.grounded,
                "total": check.total,
                "citations": [
                    {
                        "label": quote.label,
                        "chunk_id": quote.chunk_id,
                        "locator": quote.locator,
                        "url": quote.url,
                    }
                    for quote in answer.quotes
                ],
                "problems": list(check.problems),
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(answer.text)
            for quote in answer.quotes:
                print(f"  - {quote.label} ({quote.locator}): {quote.url}")
        return 0

    questions_path = args.questions or settings.rag_questions_path
    try:
        chunks = load_corpus(settings.rag_corpus_path)
        samples = load_questions(questions_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    results = run_samples(chunks, samples)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render_report(chunks, results), encoding="utf-8", newline="\n")
    summary = sample_summary(results)
    print(
        f"sample questions: {summary['questions']}  answered: {summary['answered']}  "
        f"expected chunk: {summary['expected']}  grounded: {summary['grounded']:.2f}%"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
