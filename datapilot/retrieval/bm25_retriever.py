from rank_bm25 import BM25Okapi

from .tokenizer import tokenize


class BM25Retriever:
    def __init__(self, documents: list[str]):
        self.index = BM25Okapi([tokenize(doc) for doc in documents])

    def scores(self, question: str):
        return self.index.get_scores(tokenize(question))
