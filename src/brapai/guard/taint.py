"""Taint fingerprint index and taint-flow detection."""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from brapai.guard.normalize import normalize_text
from brapai.guard.policy import Policy
from brapai.guard.rules import RuleHit
from brapai.guard.types import ActionContext
from brapai.store import Durability, Store

SENSITIVE_TOOLS = {"send_email", "http_post", "write_file", "execute", "payment"}


class TaintedStr(str):
    """A string subclass carrying an untrusted source label."""

    source_label: str

    def __new__(cls, value: str, source_label: str = "untrusted") -> "TaintedStr":
        """Create a tainted string that remains usable as plain text."""
        instance = super().__new__(cls, value)
        instance.source_label = source_label
        return instance

    def __add__(self, other: object) -> str:
        """Preserve taint when appended to a plain or tainted string."""
        result = super().__add__(str(other))
        if isinstance(other, TaintedStr):
            return TaintedStr(result, other.source_label)
        return TaintedStr(result, self.source_label)


def _utc_now() -> str:
    """Return a UTC timestamp."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class TaintItem:
    """A label and persisted source fingerprint set."""

    source_label: str
    word_hashes: frozenset[str]
    char_hashes: frozenset[str]


class TaintIndex:
    """Fingerprint-only in-memory and SQLite-backed taint registry."""

    def __init__(
        self,
        database: object | None = None,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create a taint index and optional database-backed persistence."""
        self.database = str(database) if database is not None else None
        self._items: dict[str, TaintItem] = {}
        self._store = (
            Store(self.database, durability, checkpoint_interval)
            if self.database is not None
            else None
        )
        self._load_persisted()

    def _load_persisted(self) -> None:
        """Load hash-only fingerprints from SQLite when available."""
        if self.database is None:
            return
        store = self._store
        if store is None:
            raise RuntimeError("A database-backed taint index requires a store")
        connection = store.connect()
        try:
            table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='taint_fingerprints'"
            ).fetchone()
            if table is None:
                return
            rows = connection.execute(
                "SELECT source_label, hash_kind, hash_value FROM taint_fingerprints"
            ).fetchall()
            for source in dict.fromkeys(str(row[0]) for row in rows):
                word = frozenset(
                    str(row[2]) for row in rows if str(row[0]) == source and str(row[1]) == "word"
                )
                char = frozenset(
                    str(row[2]) for row in rows if str(row[0]) == source and str(row[1]) == "char"
                )
                self._items[source] = TaintItem(source, word, char)
        finally:
            store.release(connection)

    def register(
        self,
        text: str,
        source: str = "untrusted",
        run_id: str | None = None,
    ) -> str:
        """Register text by source and retain only its hashes."""
        normalized, _ = normalize_text(text)
        words = re.findall(r"[^\W_]+", normalized.lower(), re.UNICODE)
        char_text = normalized.lower()
        word_hashes = {
            hashlib.sha256(("w:" + " ".join(words[i : i + 5])).encode()).hexdigest()
            for i in range(max(0, len(words) - 4))
        }
        char_hashes = {
            hashlib.sha256(("c:" + char_text[i : i + 12]).encode()).hexdigest()
            for i in range(max(0, len(char_text) - 11))
        }
        previous = self._items.get(source)
        if previous is not None:
            word_hashes.update(previous.word_hashes)
            char_hashes.update(previous.char_hashes)
        item = TaintItem(source, frozenset(word_hashes), frozenset(char_hashes))
        self._items[source] = item
        if self.database is not None:
            store = self._store
            if store is None:
                raise RuntimeError("A database-backed taint index requires a store")
            with store.transaction() as connection:
                run_id = run_id or ""
                if not run_id:
                    row = connection.execute("SELECT run_id FROM runs LIMIT 1").fetchone()
                    if row is not None:
                        run_id = str(row[0])
                if not run_id:
                    run_id = "taint-" + str(uuid.uuid4())
                    connection.execute(
                        "INSERT OR IGNORE INTO runs "
                        "(run_id, goal, status, created_at, updated_at, meta_json) "
                        "VALUES (?, 'taint', 'running', ?, ?, '{}')",
                        (run_id, _utc_now(), _utc_now()),
                    )
                for kind, hashes in (("word", word_hashes), ("char", char_hashes)):
                    for value in hashes:
                        connection.execute(
                            "INSERT OR IGNORE INTO taint_fingerprints "
                            "(fingerprint_id, run_id, source_label, hash_kind, "
                            "hash_value, created_at)"
                            " VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                str(uuid.uuid4()),
                                run_id,
                                source,
                                kind,
                                value,
                                _utc_now(),
                            ),
                        )
        return source

    def detect(self, text: str, policy: Policy) -> list[str]:
        """Return source labels whose fingerprints overlap argument text."""
        del policy
        normalized, _ = normalize_text(text)
        words = re.findall(r"[^\W_]+", normalized.lower(), re.UNICODE)
        word_hashes = {
            hashlib.sha256(("w:" + " ".join(words[i : i + 5])).encode()).hexdigest()
            for i in range(max(0, len(words) - 4))
        }
        char_text = normalized.lower()
        char_hashes = {
            hashlib.sha256(("c:" + char_text[i : i + 12]).encode()).hexdigest()
            for i in range(max(0, len(char_text) - 11))
        }
        sources = []
        for item in self._items.values():
            overlap = len(word_hashes & item.word_hashes) + len(char_hashes & item.char_hashes)
            if overlap >= 1:
                sources.append(item.source_label)
        return list(dict.fromkeys(sources))

    @staticmethod
    def taint_hit_static(context: ActionContext, policy: Policy) -> RuleHit | None:
        """Placeholder for engine-level taint integration."""
        del context, policy
        return None
