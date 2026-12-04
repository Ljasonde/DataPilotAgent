"""Compare four schema retrievers against a single SQLite benchmark."""

import argparse
import json
from pathlib import Path

from datapilot.eval.retrieval_metrics import macro_average, retrieval_metrics
from datapilot.retrieval.dense_retriever import DENSE_MODEL
from datapilot.retrieval.hybrid_retriever import HybridRetriever, STRATEGIES
from datapilot.retrieval.reranker import RERANK_MODEL
from datapilot.schemas import BenchmarkQuestion, SemanticIndex
from datapilot.semantic.metadata_extractor import extract_sqlite


def evaluate(dataset: Path, index_path: Path, database: Path, *, offline=False,
             dense_model=DENSE_MODEL, rerank_model=RERANK_MODEL):
    cases = [BenchmarkQuestion.model_validate_json(line) for line in dataset.read_bytes().splitlines() if line.strip()]
    if not cases or len({c.db_id for c in cases}) != 1 or len({c.question_id for c in cases}) != len(cases):
        raise ValueError("Expected unique question IDs from one nonempty database benchmark")
    index = SemanticIndex.model_validate_json(index_path.read_bytes())
    tables = extract_sqlite(database)
    if {t.table_name for t in tables} != {t.table_name for t in index.tables}:
        raise ValueError("SQLite schema and semantic index refer to different table sets")
    index.tables = tables
    retriever = HybridRetriever(index, offline=offline, dense_model=dense_model, rerank_model=rerank_model)
    summary, details = {}, {}
    for strategy in STRATEGIES:
        runs = []
        for case in cases:
            if set(case.gold_tables) - retriever.documents.keys():
                raise ValueError(f"Unknown reference tables in {case.question_id}")
            hits = retriever.search(case.question, strategy, top_k=5, include_tail=True)
            context_size = min(len(hits), 5) + sum(hit.added_by_graph for hit in hits)
            scores = retrieval_metrics([hit.table_name for hit in hits], case.gold_tables, context_size)
            runs.append({"question_id": case.question_id, "context_size": context_size,
                         "ranking": [h.model_dump() for h in hits], "metrics": scores})
        summary[strategy] = macro_average([run["metrics"] for run in runs])
        details[strategy] = runs
    return {"db_id": cases[0].db_id, "question_count": len(cases), "offline": offline,
            "dense_backend": "hashed TF cosine" if offline else dense_model,
            "rerank_backend": "lexical coverage" if offline else rerank_model,
            "context_k": 5, "summary": summary, "runs": details}


def markdown(result):
    summary = result["summary"]
    columns = list(next(iter(summary.values())))
    lines = ["# 找表消融评测", "", f"{result['db_id']} · {result['question_count']} 道题 · "
             f"{result['dense_backend']} / {result['rerank_backend']}", "",
             "| 策略 | " + " | ".join(columns) + " |", "|" + "---|" * (1 + len(columns))]
    for strategy, values in summary.items():
        lines.append("| " + strategy + " | " + " | ".join(f"{values[k]:.4f}" for k in columns) + " |")
    lines.extend(["", "指标按题宏平均。Full-Table-Hit@5 表示前五名覆盖全部目标表的问题占比。"
                  "MRR 使用该策略完整候选排名。ContextRecall 和 ContextFullHit 使用实际上下文，"
                  "基础名额为 5，R3 最多追加 2 张表，追加项排在其余候选之前。"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--offline", "--offline-embed", action="store_true")
    parser.add_argument("--dense-model", default=DENSE_MODEL)
    parser.add_argument("--rerank-model", default=RERANK_MODEL)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    directory = args.dataset.parent
    result = evaluate(args.dataset, args.index or directory/"semantic_index.json",
                      args.database or directory/"gamedw.sqlite", offline=args.offline,
                      dense_model=args.dense_model, rerank_model=args.rerank_model)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/"results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    report = markdown(result)
    (args.out/"results.md").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
