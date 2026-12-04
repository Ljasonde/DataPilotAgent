import hashlib
import re
from collections import Counter
from functools import lru_cache

import numpy as np

from .tokenizer import tokenize


DENSE_MODEL = "BAAI/bge-small-zh-v1.5"


@lru_cache(maxsize=8192)
def _bucket(term):
    return int.from_bytes(hashlib.blake2b(term.encode(), digest_size=4).digest(), "big") % 4096


def _hashed_vector(text):
    terms = list(tokenize(text))
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        terms.extend(run[i:i+2] for i in range(len(run)-1))
    vector = np.zeros(4096, dtype=np.float64)
    for term, count in Counter(terms).items():
        vector[_bucket(term)] += 1 + np.log(count)
    return vector / (np.linalg.norm(vector) or 1)


class DenseRetriever:
    def __init__(self, documents: list[str], offline=False, model_name=DENSE_MODEL):
        self.model = None
        if offline:
            self.embeddings = np.stack([_hashed_vector(doc) for doc in documents])
        else:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer(model_name)
            self.embeddings = self.model.encode(documents, normalize_embeddings=True, show_progress_bar=False)

    def scores(self, question: str):
        if self.model is None:
            query = _hashed_vector(question)
        else:
            query = self.model.encode("为这个句子生成表示以用于检索相关文章：" + question,
                                      normalize_embeddings=True, show_progress_bar=False)
        return self.embeddings @ query
