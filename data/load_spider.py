"""Standardized Spider / BIRD SQLite benchmark loader and SemanticIndex builder."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from datapilot.executor.readonly_runner import ReadonlySqlRunner
from datapilot.schemas import BenchmarkQuestion, LineageGraph, SemanticIndex
from datapilot.semantic.metadata_extractor import extract_sqlite
from datapilot.semantic.sql_ast_lineage import physical_tables


def _locate_db(db_root: Path, db_id: str) -> Path | None:
    candidates = [
        db_root / db_id / f"{db_id}.sqlite",
        db_root / db_id / f"{db_id}.db",
        db_root / f"{db_id}.sqlite",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def convert_spider_or_bird(
    json_path: str | Path,
    db_root: str | Path,
    out_jsonl: str | Path,
    *,
    index_out_dir: str | Path | None = None,
    limit: int | None = None,
    verify_exec: bool = True,
    prefix: str = "EXT",
) -> dict[str, int]:
    """Convert Spider or BIRD dev.json into DataPilot BenchmarkQuestion JSONL and optional per-DB SemanticIndex files."""
    json_path = Path(json_path)
    db_root = Path(db_root)
    out_jsonl = Path(out_jsonl)
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    raw_items = json.loads(json_path.read_text(encoding="utf-8"))
    if limit is not None:
        raw_items = raw_items[:limit]

    questions: list[BenchmarkQuestion] = []
    runners: dict[str, ReadonlySqlRunner] = {}
    built_indices: set[str] = set()
    skipped_missing_db = 0
    skipped_invalid_sql = 0

    idx_dir = Path(index_out_dir) if index_out_dir is not None else None
    if idx_dir is not None:
        idx_dir.mkdir(parents=True, exist_ok=True)

    for i, item in enumerate(raw_items, 1):
        db_id = str(item.get("db_id") or "").strip()
        question_text = str(item.get("question") or "").strip()
        gold_sql = str(item.get("SQL") or item.get("query") or "").strip()
        if not db_id or not question_text or not gold_sql:
            skipped_invalid_sql += 1
            continue

        db_file = _locate_db(db_root, db_id)
        if db_file is None:
            skipped_missing_db += 1
            continue

        try:
            gold_tables = physical_tables(gold_sql, dialect="sqlite")
        except Exception:
            skipped_invalid_sql += 1
            continue
        if not gold_tables:
            skipped_invalid_sql += 1
            continue

        if verify_exec:
            runner = runners.get(db_id)
            if runner is None:
                runner = ReadonlySqlRunner(db_file)
                runners[db_id] = runner
            res = runner.execute_raw_readonly(gold_sql, timeout_ms=3000, max_rows=50)
            if not res.ok:
                skipped_invalid_sql += 1
                continue

        if idx_dir is not None and db_id not in built_indices:
            tables = extract_sqlite(db_file)
            sem_idx = SemanticIndex(tables=tables, graph=LineageGraph(edges=[], joins=[]), metrics=[])
            (idx_dir / f"{db_id}_semantic_index.json").write_text(
                sem_idx.model_dump_json(indent=2), encoding="utf-8"
            )
            built_indices.add(db_id)

        difficulty = str(item.get("difficulty") or ("multi_join" if len(gold_tables) > 1 else "single_table"))
        evidence = str(item.get("evidence") or "").strip()
        full_q = f"{question_text}\n[Hint] {evidence}" if evidence else question_text

        questions.append(
            BenchmarkQuestion(
                question_id=f"{prefix}-{i:04d}",
                db_id=db_id,
                question=full_q,
                gold_tables=gold_tables,
                gold_sql=gold_sql,
                difficulty=difficulty,
                tags=["external", db_id],
            )
        )

    out_jsonl.write_text(
        "\n".join(q.model_dump_json() for q in questions) + ("\n" if questions else ""),
        encoding="utf-8",
    )
    return {
        "converted": len(questions),
        "databases": len(built_indices) if idx_dir is not None else len({q.db_id for q in questions}),
        "skipped_missing_db": skipped_missing_db,
        "skipped_invalid_sql": skipped_invalid_sql,
    }


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Load Spider/BIRD SQLite dataset into DataPilot JSONL format")
    parser.add_argument("--json", required=True, help="Path to Spider/BIRD dev.json")
    parser.add_argument("--db-root", required=True, help="Directory containing <db_id>/<db_id>.sqlite")
    parser.add_argument("--out", required=True, help="Output benchmark JSONL path")
    parser.add_argument("--index-dir", default=None, help="Optional directory to emit per-db semantic_index.json")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--no-verify", action="store_true")
    args = parser.parse_args()

    stats = convert_spider_or_bird(
        args.json,
        args.db_root,
        args.out,
        index_out_dir=args.index_dir,
        limit=args.limit,
        verify_exec=not args.no_verify,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()
