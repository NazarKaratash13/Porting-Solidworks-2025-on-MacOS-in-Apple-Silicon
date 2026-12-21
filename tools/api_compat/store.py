"""SQLite storage; the corpus, raw traces, and resulting indexes belong in private work directories."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import struct

from . import image

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE image(id INTEGER PRIMARY KEY, role TEXT, path TEXT, name TEXT, machine TEXT, sha256 TEXT,
                   builtin INTEGER, managed INTEGER, warnings TEXT, error TEXT, UNIQUE(role,path));
CREATE TABLE imp(id INTEGER PRIMARY KEY, image_id INTEGER REFERENCES image(id), dll TEXT, symbol TEXT,
                 kind TEXT, iat_rva INTEGER, managed_rva INTEGER, detail TEXT);
CREATE INDEX imp_api ON imp(dll,symbol);
CREATE INDEX imp_image ON imp(image_id);
CREATE TABLE exp(image_id INTEGER REFERENCES image(id), symbol TEXT, ordinal INTEGER, rva INTEGER, forward TEXT);
CREATE INDEX exp_symbol ON exp(image_id,symbol);
CREATE INDEX exp_ordinal ON exp(image_id,ordinal);
CREATE TABLE apiset(image_id INTEGER REFERENCES image(id), contract TEXT, alias TEXT, host TEXT);
CREATE INDEX apiset_contract ON apiset(image_id,contract,alias);
CREATE INDEX image_match ON image(role,name,machine);
CREATE TABLE hint(image_id INTEGER REFERENCES image(id), kind TEXT, value TEXT, rva INTEGER);
CREATE TABLE site(import_id INTEGER REFERENCES imp(id), rva INTEGER, instruction TEXT, PRIMARY KEY(import_id,rva));
CREATE TABLE audit(cohort TEXT, dll TEXT, symbol TEXT, status TEXT, detail TEXT, PRIMARY KEY(cohort,dll,symbol));
CREATE TABLE trace_run(id INTEGER PRIMARY KEY, label TEXT, input_sha256 TEXT, options TEXT,
                       UNIQUE(label,input_sha256,options));
CREATE TABLE event(id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES trace_run(id), line INTEGER,
                   tick TEXT, thread TEXT, kind TEXT, dll TEXT, symbol TEXT, detail TEXT);
CREATE INDEX event_api ON event(dll,symbol);
CREATE INDEX event_run ON event(run_id);
CREATE TABLE contract(cohort TEXT, dll TEXT, symbol TEXT, status TEXT, detail TEXT,
                      PRIMARY KEY(cohort,dll,symbol));
PRAGMA user_version=1;
"""


def connect(path):
    if not path.is_file():
        raise ValueError(f"Index is missing: {path}")
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        db.close()
        raise ValueError("Unsupported database schema")
    return db


@contextmanager
def create(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise ValueError(f"Refusing to overwrite an existing index: {path}")
    tmp = path.with_suffix(path.suffix + ".partial")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    db = sqlite3.connect(tmp)
    try:
        db.executescript(SCHEMA)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
        db.close()
        os.link(tmp, path)
    finally:
        db.close()
        tmp.unlink(missing_ok=True)


def dumps(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def set_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, dumps(value)))


def scan_image(db, path, role, hints=False):
    import pefile
    try:
        result = image.inspect(path, include_imports=role == "cad", hints=hints)
        sha = image.digest(path)
    except (OSError, ValueError, TypeError, AttributeError, IndexError, struct.error, pefile.PEFormatError) as error:
        db.execute("INSERT INTO image(role,path,name,error) VALUES (?,?,?,?)",
                   (role, str(path), path.name.casefold(), str(error)))
        return False
    ident = db.execute("INSERT INTO image(role,path,name,machine,sha256,builtin,managed,warnings) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       (role, str(path), path.name.casefold(), result["machine"], sha,
                        result["builtin"], result["managed"], dumps(result["warnings"]))).lastrowid
    db.executemany("INSERT INTO imp(image_id,dll,symbol,kind,iat_rva,managed_rva,detail) VALUES (?,?,?,?,?,?,?)",
                   [(ident, *row[:-1], dumps(row[-1])) for row in result["imports"]])
    for key, table in (("exports", "exp"), ("apisets", "apiset"), ("hints", "hint")):
        size = {"exp": 5, "apiset": 4, "hint": 4}[table]
        db.executemany(f"INSERT INTO {table} VALUES ({','.join('?'*size)})",
                       [(ident, *row) for row in result[key]])
    return True


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]
