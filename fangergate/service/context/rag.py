"""The base code and documentation closest to a change, by embedding.

The index lives with the repository graph and is filled a few files per run,
those near the change first. Text is redacted before it is embedded or stored,
and every call goes through the cost ledger.
"""

import json
import logging
import os
import posixpath
import sqlite3
from collections.abc import Callable
from contextlib import closing

import boto3
import sqlite_vec
from botocore.config import Config

from fangergate.service import ledger
from fangergate.service.context import graph, repo
from fangergate.service.context.redact import redactor

MODEL = "amazon.titan-embed-text-v2:0"
DIMENSIONS = 512
MAX_NEW = 300  # chunks embedded per run: under USD 0.01 of the pull request's cap
CHUNK_LINES = 60
CHUNK_CHARS = 4_000
MAX_FILE = 100_000  # characters; longer files are mostly data
MATCHES = 8
_DOCS = (".md", ".rst", ".txt")
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS rag_files (path TEXT PRIMARY KEY, oid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rag_chunks (
  id INTEGER PRIMARY KEY, path TEXT, start INTEGER, text TEXT);
CREATE INDEX IF NOT EXISTS rag_chunks_path ON rag_chunks (path);
CREATE VIRTUAL TABLE IF NOT EXISTS rag_vectors USING vec0(
  embedding float[{DIMENSIONS}] distance_metric=cosine);
"""

Embedder = Callable[[str], tuple[list[float], int]]  # text -> (vector, input tokens)


def titan() -> Embedder | None:
    """Titan through Bedrock; None without credentials or with the LLM stage off."""
    if os.environ.get("FANGERGATE_LLM_PROVIDER", "").strip() == "off":
        return None
    session = boto3.session.Session()
    if session.get_credentials() is None:
        return None
    client = session.client(
        "bedrock-runtime",
        region_name=os.environ.get("AWS_REGION") or "us-east-2",
        config=Config(connect_timeout=10, read_timeout=30, retries={"total_max_attempts": 2}),
    )

    def embed(text: str) -> tuple[list[float], int]:
        body = {"inputText": text, "dimensions": DIMENSIONS, "normalize": True}
        response = client.invoke_model(modelId=MODEL, body=json.dumps(body))
        answer = json.loads(response["body"].read())
        return answer["embedding"], answer["inputTextTokenCount"]

    return embed


def _vector(embed: Embedder, text: str) -> bytes:
    with ledger.call(MODEL, "embedding", text, 0) as entry:
        vector, tokens = embed(text)
        entry.done(tokens, 0, "")  # the vector itself is kept in the index
    return sqlite_vec.serialize_float32(vector)


def chunks(text: str, starts: set[int]) -> list[tuple[int, str]]:
    """(first line, text) pieces, cut where a definition starts when one is near."""
    lines = text.splitlines()
    pieces, first = [], 0
    for index in range(1, len(lines) + 1):
        size = index - first
        cut = size >= CHUNK_LINES or (index + 1 in starts and size >= CHUNK_LINES // 3)
        if cut or index == len(lines):
            piece = "\n".join(lines[first:index])[:CHUNK_CHARS]
            if piece.strip():
                pieces.append((first + 1, piece))
            first = index
    return pieces


def _open(repo_dir: str) -> sqlite3.Connection:
    db = sqlite3.connect(graph.cache_path(repo_dir), timeout=60)
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)
    db.executescript(_SCHEMA)
    return db


def _forget(db: sqlite3.Connection, path: str) -> None:
    db.execute("DELETE FROM rag_vectors WHERE rowid IN"
               " (SELECT id FROM rag_chunks WHERE path = ?)", (path,))  # fmt: skip
    db.execute("DELETE FROM rag_chunks WHERE path = ?", (path,))
    db.execute("DELETE FROM rag_files WHERE path = ?", (path,))


def _index(db, repo_dir: str, base: graph.Graph, tree: dict, near: set[str], embed) -> int:
    """Embed what changed since the last run; return how many files are left."""
    wanted = {p: o for p, o in tree.items() if p in base.files or p.lower().endswith(_DOCS)}
    known = dict(db.execute("SELECT path, oid FROM rag_files"))
    with db:
        for path in known.keys() - wanted.keys():
            _forget(db, path)
    folders = {posixpath.dirname(p) for p in near}
    stale = sorted(
        (p for p, oid in wanted.items() if known.get(p) != oid),
        key=lambda p: (p not in near, posixpath.dirname(p) not in folders, p),
    )
    batch = stale[:MAX_NEW]  # at least a chunk each
    blobs = repo.read(repo_dir, [wanted[p] for p in batch])
    texts = {}
    for path in batch:
        content = blobs[wanted[path]] or b""
        text = "" if b"\0" in content else content.decode(errors="replace")
        texts[path] = text if len(text) <= MAX_FILE else ""
    hide = redactor(list(texts.values()))

    new = done = 0
    for path in batch:
        symbols = base.files.get(path, graph.File()).symbols
        pieces = chunks(hide(texts[path]), {start for _, _, start, _ in symbols})
        if new and new + len(pieces) > MAX_NEW:
            break
        pieces = pieces[:MAX_NEW]
        # Calls first, then one short transaction: other runs share this file.
        vectors = [_vector(embed, f"{path}\n{piece}") for _, piece in pieces]
        with db:
            _forget(db, path)
            for (start, piece), vector in zip(pieces, vectors):
                row = db.execute(
                    "INSERT INTO rag_chunks (path, start, text) VALUES (?, ?, ?)",
                    (path, start, piece),
                ).lastrowid
                db.execute("INSERT INTO rag_vectors (rowid, embedding) VALUES (?, ?)", (row, vector))
            db.execute("INSERT INTO rag_files VALUES (?, ?)", (path, wanted[path]))
        new += len(pieces)
        done += 1
    return len(stale) - done


def related(
    repo_dir: str,
    sha: str,
    base: graph.Graph,
    changed: set[str],
    query: str,
    embed: Embedder,
) -> tuple[list[tuple[str, int, str]], list[str]]:
    """((path, first line, text) matches, what was left out) for `query` at `sha`."""
    omitted = []
    try:
        near = {e.src for p in changed for e in base.into(p, "imports")}
        near |= {e.dst for p in changed for e in base.out(p, "imports")}
        with closing(_open(repo_dir)) as db:
            tree = repo.tree(repo_dir, sha)
            left = _index(db, repo_dir, base, tree, near - changed, embed)
            if left:
                omitted.append(f"retrieval: {left} files not indexed yet")
            rows = db.execute(
                "SELECT rowid FROM rag_vectors WHERE embedding MATCH ? AND k = ?"
                " ORDER BY distance",
                (_vector(embed, query[:CHUNK_CHARS]), MATCHES * 5),
            ).fetchall()
            found = []
            for (row,) in rows:
                path, start, text = db.execute(
                    "SELECT path, start, text FROM rag_chunks WHERE id = ?", (row,)
                ).fetchone()
                if path in tree and path not in changed:
                    found.append((path, start, text))
        return found[:MATCHES], omitted
    except ledger.BudgetExceeded:
        return [], [*omitted, "retrieval: the cost cap would be passed"]
    except Exception as error:
        # Retrieval only adds context. No message: it may quote audited content.
        logging.getLogger(__name__).warning("retrieval failed: %s", type(error).__name__)
        return [], [*omitted, "retrieval: failed"]
