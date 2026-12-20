"""Retrieval over the help-centre docs (the "R" in RAG).

Each markdown file is split into sections at '##' headings. Sections are indexed
with TF-IDF (word features and character n-gram features) and ranked by cosine
similarity.

Why TF-IDF and not embeddings? The help centre is small (~30 sections), TF-IDF
needs no API calls, is deterministic (good for tests and evals) and is easy to
debug: you can see exactly which words matched. The `search` interface is the
only thing the agent depends on, so it can be swapped for an embedding model
later without touching the agent.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app import config


@dataclass
class Chunk:
    source: str      # file name, e.g. deposits_withdrawals.md
    title: str       # "Doc title > Section"
    text: str


def load_chunks() -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(config.KNOWLEDGE_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        doc_title = raw.splitlines()[0].lstrip("# ").strip()
        # split on level-2 headings, keep the intro as its own section
        parts = re.split(r"\n(?=## )", raw)
        for part in parts:
            lines = part.strip().splitlines()
            heading = lines[0].lstrip("# ").strip()
            title = doc_title if heading == doc_title else f"{doc_title} > {heading}"
            body = "\n".join(lines[1:]).strip()
            if body:
                chunks.append(Chunk(path.name, title, body))
    return chunks


class HelpCenterIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        # The section heading is repeated so its words weigh a bit more than body words.
        docs = [f"{c.title} {c.title.split(' > ')[-1]} {c.text}" for c in chunks]
        # Two views of the text, averaged:
        #  - word unigrams+bigrams catch exact terms ("take profit", "2FA")
        #  - character n-grams catch word variants ("weekend"/"weekends", "verify"/"verification")
        self.word_vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        self.char_vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
        self.word_matrix = self.word_vec.fit_transform(docs)
        self.char_matrix = self.char_vec.fit_transform(docs)

    def search(self, query: str, k: int = 3) -> list[dict]:
        word_scores = cosine_similarity(self.word_vec.transform([query]), self.word_matrix)[0]
        char_scores = cosine_similarity(self.char_vec.transform([query]), self.char_matrix)[0]
        scores = 0.5 * word_scores + 0.5 * char_scores
        best = scores.argsort()[::-1][:k]
        return [
            {
                "source": self.chunks[i].source,
                "title": self.chunks[i].title,
                "text": self.chunks[i].text,
                "score": round(float(scores[i]), 3),
            }
            for i in best
            if scores[i] > 0
        ]


@lru_cache(maxsize=1)
def get_index() -> HelpCenterIndex:
    return HelpCenterIndex(load_chunks())
