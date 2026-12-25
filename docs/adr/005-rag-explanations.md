# ADR-005: Lexical retrieval and extractive cited answers for the explanation layer

- Status: accepted
- Date: 2026-12-26
- Deciders: project author

## Context

The proposal asks for Document Question Answering over RA 7581 and DA/DTI
advisories, with a citation on every claim and a target groundedness of 100%.
The project runs at zero cost and must work on a laptop and in CI without a
database server or a model download.

The proposal names Postgres + pgvector and local `bge-m3` embeddings. That is
still the deploy target, but `bge-m3` is a large download and a GPU or several
GB of RAM to be fast, and it does not fit the CI `quality` job.

## Decision

- **Corpus.** Eight public documents, 109 chunks, stored in
  `data/rag/corpus.jsonl` (committed): RA 7581 (24 sections), four DA news
  advisories (one chunk each), and the three DTI SRP bulletins (one validity
  chunk and one chunk per SRP category). Raw source files stay in
  `data/raw/rag` and `data/raw/dti` (gitignored).
- **Retrieval.** Okapi BM25 in pure Python (`Bm25Index`) with a light stemmer
  and no stopword model. A definition question (`What is ...?`) gives a small
  bonus to a sentence that contains a definition cue (`which is`, `means`,
  `is defined as`, `refers to`).
- **Answers.** Extractive only. Each answer is one or two sentences copied
  from a corpus chunk, followed by a citation marker with the chunk label. A
  question with no matching chunk is refused. No free-form text is generated.
- **Grounding check.** `check_grounding` confirms that every marker resolves to
  a corpus chunk, the chunk id matches the label, the sentence is in that
  chunk, and the citation has a URL. The ten sample questions in
  `data/rag/questions.json` must stay at 100% grounded and must cite their
  expected chunk in `tests/test_explain.py`.
- **Deploy target.** When the explanation service is deployed, the same chunk
  records go to Postgres + pgvector with `bge-m3` embeddings. Retrieval and
  answer code stay behind the same small interface.

## Consequences

Positive:

- Zero downloads, zero cost, deterministic answers, runs in CI and offline.
- Groundedness is 100% by construction and checked on every test run.
- The corpus is small and readable, so a reviewer can check any answer by hand.

Negative:

- BM25 matches words, not meaning. A question that shares no word with a
  passage will not find it.
- The statute uses long list sentences, so some answers quote a full list.
- Extractive answers read like the source, not like a short explanation.

## Alternatives considered

- **`bge-m3` embeddings and pgvector now.** Better recall on paraphrases, but
  adds a large model download and a database server to the CI job. Rejected
  for Day 13.
- **A generator model over the retrieved passages.** Free-form text is harder
  to ground and can add claims that no source makes. Rejected for v1; the
  proposal's target is 100% groundedness.
- **Chunk statute sections by numbered item.** Helps short keyword questions
  such as `What is hoarding?`, but mixes headings and list items and changes
  every citation. Rejected for now; the section-level chunk is easy to audit.
