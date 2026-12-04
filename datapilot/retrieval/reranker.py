from .tokenizer import tokenize


RERANK_MODEL = "BAAI/bge-reranker-base"


class Reranker:
    def __init__(self, offline=False, model_name=RERANK_MODEL):
        self.model = None
        if not offline:
            from sentence_transformers import CrossEncoder

            self.model = CrossEncoder(model_name, max_length=512)

    def scores(self, question: str, documents: list[str]):
        if self.model is not None:
            return self.model.predict([(question, doc) for doc in documents], show_progress_bar=False)
        query = set(tokenize(question))
        result = []
        for doc in documents:
            title, _, detail = doc.partition("\n")
            title_hits = query.intersection(tokenize(title))
            all_hits = query.intersection(tokenize(detail)) | title_hits
            result.append((len(all_hits) + len(title_hits)) / max(1, len(query)))
        return result
