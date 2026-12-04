import re
from collections import Counter, defaultdict
from itertools import combinations

from datapilot.schemas import RetrievalHit, SemanticIndex

from .bm25_retriever import BM25Retriever
from .dense_retriever import DENSE_MODEL, DenseRetriever
from .reranker import RERANK_MODEL, Reranker


STRATEGIES = ("R0_BM25", "R1_Dense", "R2_Hybrid_RRF", "R3_Hybrid_Rerank_Graph")


def _documents(index):
    metrics = defaultdict(list)
    for metric in index.metrics:
        for name in metric.recommended_tables:
            metrics[name].extend([metric.name, *metric.aliases])
    docs = {}
    for table in index.tables:
        fields = " ".join(f"{c.name} {c.comment}" for c in table.columns)
        docs[table.table_name] = (
            f"{table.table_name} {table.layer} {table.domain} {table.comment}\n"
            f"{fields}\n{' '.join(metrics[table.table_name])}"
        )
    return docs


def _rerank_documents(index):
    """Concise natural-language table summaries for Cross-Encoder reranking."""
    metrics = defaultdict(list)
    for metric in index.metrics:
        for name in metric.recommended_tables:
            metrics[name].extend([metric.name, *metric.aliases])
    docs = {}
    for table in index.tables:
        col_notes = [c.comment or c.name for c in table.columns if c.comment or c.name]
        metric_str = "、".join(dict.fromkeys(metrics[table.table_name]))
        summary = f"{table.table_name} {table.comment or table.domain}（{table.domain}，{table.layer}层）"
        if col_notes:
            summary += f"；包含字段：{'、'.join(col_notes)}"
        if metric_str:
            summary += f"；关联指标：{metric_str}"
        docs[table.table_name] = summary
    return docs


def _neighbors(graph):
    joins = Counter()
    for edge in graph.joins:
        pair = tuple(sorted((edge.left_table, edge.right_table)))
        # Composite join keys from the same join should not multiply its frequency.
        joins[pair] = max(joins[pair], edge.frequency)
    provenance = defaultdict(set)
    for edge in graph.edges:
        if edge.upstream_col is None:
            pair = tuple(sorted((edge.upstream_table, edge.downstream_table)))
            provenance[pair].add(edge.source_query_id)
    neighbors = defaultdict(dict)
    for left, right in joins.keys() | provenance.keys():
        if left != right:
            weight = joins[left, right] + len(provenance[left, right])
            neighbors[left][right] = neighbors[right][left] = weight
    return neighbors


def _matches(question, term):
    if not term:
        return False
    pattern = re.escape(term)
    if term.isascii():
        pattern = rf"(?<![a-zA-Z0-9]){pattern}(?![a-zA-Z0-9])"
    return re.search(pattern, question, re.I) is not None


def reciprocal_rank_fusion(rankings, depth=15, offset=60):
    result = Counter()
    for ranking in rankings:
        for rank, name in enumerate(ranking[:depth], 1):
            result[name] += 1 / (offset + rank)
    return result


class HybridRetriever:
    def __init__(self, index: SemanticIndex, *, offline=False, dense_model=DENSE_MODEL,
                 rerank_model=RERANK_MODEL, reranker=None):
        self.documents = _documents(index)
        self.rerank_documents = _rerank_documents(index)
        if not self.documents:
            raise ValueError("A semantic index must contain at least one table")
        self.names = sorted(self.documents)
        self.texts = [self.documents[name] for name in self.names]
        self.sparse = BM25Retriever(self.texts)
        self.offline = offline
        self.dense_model = dense_model
        self.rerank_model = rerank_model
        self.dense = None
        self.reranker = reranker
        self._custom_reranker = reranker is not None
        self.neighbors = _neighbors(index.graph)
        self.metrics = index.metrics

    def _expand(self, question, selected):
        anchors = selected[:3]
        bridges = Counter()
        for left, right in combinations(anchors, 2):
            a, b = self.neighbors[left], self.neighbors[right]
            for name in a.keys() & b.keys():
                bridges[name] += min(a[name], b[name])
        proposed = sorted(bridges, key=lambda n: (-bridges[n], n))
        for metric in self.metrics:
            if any(_matches(question, term) for term in [metric.name, *metric.aliases]):
                proposed.extend(metric.recommended_tables)
        return [n for n in dict.fromkeys(proposed) if n in self.documents and n not in selected][:2]

    def search(self, question: str, strategy=STRATEGIES[-1], top_k=5, *, include_tail=False):
        """Return the schema context. Evaluation can also request the remaining ranked candidates."""
        if strategy not in STRATEGIES or top_k < 1:
            raise ValueError("Unknown strategy or nonpositive top_k")
        hits = {name: RetrievalHit(table_name=name) for name in self.names}

        def rank(values, field):
            for name, value in zip(self.names, values, strict=True):
                setattr(hits[name], field, float(value))
            return sorted(self.names, key=lambda n: -getattr(hits[n], field))

        if strategy != STRATEGIES[1]:
            sparse = rank(self.sparse.scores(question), "bm25_score")
        if strategy != STRATEGIES[0]:
            if self.dense is None:
                self.dense = DenseRetriever(self.texts, self.offline, self.dense_model)
            dense = rank(self.dense.scores(question), "dense_score")
        if strategy == STRATEGIES[0]:
            ranked, field = sparse, "bm25_score"
        elif strategy == STRATEGIES[1]:
            ranked, field = dense, "dense_score"
        else:
            fused = reciprocal_rank_fusion([sparse, dense])
            for name, score in fused.items():
                hits[name].rrf_score = score
            ranked = sorted(fused, key=lambda n: (-fused[n], n))
            field = "rrf_score"
        for name in ranked:
            hits[name].final_score = getattr(hits[name], field)

        if strategy != STRATEGIES[3]:
            return [hits[n] for n in (ranked if include_tail else ranked[:top_k])]

        candidates = ranked[:12]
        if self.reranker is None:
            self.reranker = Reranker(self.offline, self.rerank_model)
        rerank_inputs = (
            [self.documents[n] for n in candidates]
            if self._custom_reranker or self.offline
            else [self.rerank_documents[n] for n in candidates]
        )
        scores = [float(v) for v in self.reranker.scores(question, rerank_inputs)]
        for name, value in zip(candidates, scores, strict=True):
            hits[name].rerank_score = value

        if self._custom_reranker:
            for name in candidates:
                hits[name].final_score = hits[name].rerank_score
            candidates.sort(key=lambda n: -hits[n].final_score)
        else:
            # Two-stage calibrated late fusion: preserve strong RRF exact-identifier signal
            # while incorporating Cross-Encoder semantic precision.
            rrf_vals = [hits[n].rrf_score for n in candidates]
            r_min, r_max = min(rrf_vals), max(rrf_vals)
            s_min, s_max = min(scores), max(scores)
            r_span = (r_max - r_min) or 1.0
            s_span = (s_max - s_min) or 1.0
            for name in candidates:
                rrf_norm = (hits[name].rrf_score - r_min) / r_span
                rerank_norm = (hits[name].rerank_score - s_min) / s_span
                hits[name].final_score = 0.65 * rrf_norm + 0.35 * rerank_norm
            candidates.sort(key=lambda n: (-hits[n].final_score, -hits[n].rrf_score))

        selected = candidates[:top_k]
        additions = self._expand(question, selected)
        for name in additions:
            hits[name].added_by_graph = True
        context = selected + additions
        if include_tail:
            context.extend(n for n in candidates[len(selected):] + ranked[12:] if n not in additions)
        return [hits[n] for n in context]
