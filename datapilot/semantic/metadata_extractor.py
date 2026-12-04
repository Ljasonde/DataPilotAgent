"""Read physical schema, keys and bounded, masked samples without altering the database."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from datapilot.schemas import ColumnMeta, TableMeta


def _quote(identifier, delimiter):
    return delimiter + identifier.replace(delimiter, delimiter * 2) + delimiter


def _layer(name):
    prefix = name.partition("_")[0]
    return prefix if prefix in {"ods", "dwd", "dws", "ads"} else "external"


def _annotate(ddl):
    # SQLite has no COMMENT catalog. Read the optional GameDW inline DDL annotations.
    header = re.search(r"\(\s*/\*\s*([^|*]+?)\s*\|\s*([^*]+?)\s*\*/", ddl)
    fields = dict(re.findall(r"^\s*(\w+)\s+[^\n/]*?/\*\s*([^*]+?)\s*\*/", ddl, re.M))
    domain, comment = header.groups() if header else ("external", "")
    return domain, comment, fields


_SENSITIVE = re.compile(r"(?:^|_)(?:id|email|mail|phone|mobile|address|name|password|token|secret|ip|ssn|passport)(?:_|$)", re.I)
_PII = re.compile(
    r"(?:^|_)(?:email|mail|phone|telephone|mobile|address|password|token|secret|ip|ipv4|ipv6|ssn|passport|"
    r"username|surname|firstname|lastname|(?:first|last|full|given|family)_name|api_key|"
    r"(?:user|account|customer|player|person)_(?:id|name))(?:_|$)", re.I)
_PUBLIC_TEXT = {"os", "day", "reg_day", "last_day", "ab_group", "status", "pay_status",
                "activity", "quest", "category", "channel", "item", "mode", "server_id"}


_PEOPLE_TABLE = re.compile(r"(?:^|_)(?:users?|people|persons?|employees?|customers?|patients?|accounts?)(?:_|$)", re.I)


def _attach_samples(columns, rows, trusted_labels=False, table_name=""):
    for row in rows:
        for index, column in enumerate(columns):
            value = row[index]
            if value is None:
                continue
            field = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", column.name)
            field = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", field).lower()
            public = trusted_labels and field in _PUBLIC_TEXT
            sensitive = _SENSITIVE if trusted_labels else _PII
            short_text = isinstance(value, str) and len(value) <= 32
            personal_name = field == "name" and _PEOPLE_TABLE.search(table_name)
            if (sensitive.search(field) or personal_name) and not public:
                value = "[已脱敏]"
            elif not isinstance(value, (int, float)) and not (public or (not trusted_labels and short_text)):
                value = "[已脱敏]"
            if value not in column.sample_values:
                column.sample_values.append(value)


def extract_sqlite(path: str | Path, sample_size: int = 3) -> list[TableMeta]:
    if not 0 <= sample_size <= 100:
        raise ValueError("sample_size must be between 0 and 100")
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("BEGIN")
        tables = []
        for name, ddl in conn.execute("""
            SELECT name,sql FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name
        """):
            quoted = _quote(name, '"')
            domain, label, comments = _annotate(ddl)
            refs = {}
            for seq, target, source, dest in conn.execute(
                'SELECT seq,"table","from","to" FROM pragma_foreign_key_list(?)', (name,)
            ):
                if dest is None:
                    pk = conn.execute("SELECT name FROM pragma_table_info(?) WHERE pk=?",
                                      (target, seq + 1)).fetchone()
                    dest = pk[0] if pk else None
                refs[source] = f"{target}.{dest}" if dest else target
            columns = [ColumnMeta(name=field, dtype=dtype, comment=comments.get(field, ""),
                                  is_pk=bool(pk), fk_target=refs.get(field))
                       for field, dtype, pk in conn.execute(
                           "SELECT name,type,pk FROM pragma_table_xinfo(?) WHERE hidden!=1 ORDER BY cid", (name,))]
            rows = conn.execute(f"SELECT * FROM {quoted} LIMIT ?", (sample_size,))
            _attach_samples(columns, rows, trusted_labels=bool(label) and _layer(name) != "external", table_name=name)
            tables.append(TableMeta(table_name=name, layer=_layer(name), domain=domain, comment=label,
                                    columns=columns, row_count=conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0],
                                    ddl=ddl))
        return tables


def extract_mysql(connection, database: str, sample_size: int = 3) -> list[TableMeta]:
    """Read a MySQL database using an existing DB-API connection with tuple cursors."""
    if not 0 <= sample_size <= 100:
        raise ValueError("sample_size must be between 0 and 100")
    tables = []
    with closing(connection.cursor()) as cur:
        cur.execute("""SELECT TABLE_NAME,TABLE_COMMENT FROM information_schema.TABLES
                       WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME""", (database,))
        for name, comment in cur.fetchall():
            target = _quote(database, "`") + "." + _quote(name, "`")
            cur.execute("""SELECT COLUMN_NAME,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME
                           FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s
                           AND REFERENCED_TABLE_NAME IS NOT NULL""", (database, name))
            refs = {field: f"{parent}.{key}" for field, parent, key in cur.fetchall()}
            cur.execute("""SELECT COLUMN_NAME,COLUMN_TYPE,COLUMN_COMMENT,COLUMN_KEY FROM information_schema.COLUMNS
                           WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION""", (database, name))
            columns = [ColumnMeta(name=field, dtype=dtype, comment=label, is_pk=key == "PRI", fk_target=refs.get(field))
                       for field, dtype, label, key in cur.fetchall()]
            cur.execute(f"SELECT * FROM {target} LIMIT %s", (sample_size,))
            _attach_samples(columns, cur.fetchall(), table_name=name)
            cur.execute(f"SELECT COUNT(*) FROM {target}")
            count = cur.fetchone()[0]
            cur.execute(f"SHOW CREATE TABLE {target}")
            tables.append(TableMeta(table_name=name, layer=_layer(name), domain="external", comment=comment,
                                    row_count=count, columns=columns, ddl=cur.fetchone()[1]))
    return tables
