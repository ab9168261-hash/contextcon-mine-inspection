"""Shared context interface and its local and Meko implementations."""

from contextlib import asynccontextmanager, closing, contextmanager
from dataclasses import asdict, dataclass
import json
import re
import sqlite3
from typing import Protocol
from urllib.parse import quote, quote_plus
from uuid import uuid4


@dataclass(frozen=True)
class Record:
    id: str
    actor: str
    kind: str
    asset: str
    signal: str
    summary: str
    rationale: str
    sources: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, data: str) -> "Record":
        fields = json.loads(data)
        fields["sources"] = tuple(fields.get("sources", ()))
        return cls(**fields)


class SharedMemory(Protocol):
    async def write(self, record: Record) -> None: ...
    async def read(self) -> list[Record]: ...


class LocalMemory:
    def __init__(self):
        self._records: dict[str, Record] = {}

    async def write(self, record: Record) -> None:
        if self._records.setdefault(record.id, record) != record:
            raise ValueError(f"Record ID already used: {record.id}")

    async def read(self) -> list[Record]:
        return list(self._records.values())


class SqliteMemory:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    @classmethod
    @contextmanager
    def open(cls, path, *, reset=False):
        with closing(sqlite3.connect(path)) as connection, connection:
            # Reserve the write lock before reading the case IDs and hold it for the run.
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS records (id TEXT NOT NULL PRIMARY KEY, body TEXT NOT NULL)"
            )
            if reset:
                connection.execute("DELETE FROM records")
            yield cls(connection)

    async def write(self, record: Record) -> None:
        result = self.connection.execute(
            "INSERT INTO records (id, body) VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
            (record.id, json.dumps(asdict(record))),
        )
        if result.rowcount == 0:
            body, = self.connection.execute("SELECT body FROM records WHERE id = ?", (record.id,)).fetchone()
            if Record.from_json(body) != record:
                raise ValueError(f"Record ID already used: {record.id}")

    async def read(self) -> list[Record]:
        return [Record.from_json(body) for body, in self.connection.execute(
            "SELECT body FROM records ORDER BY rowid"
        )]


_CREDENTIAL = re.compile(
    r"""(?ix)
    (\b(?:authorization|(?:meko[_-])?api[_ -]?key|(?:access[_ -]?)?token|password|secret)\b
    ["']?\s*[:=]\s*|\bbearer\s+)
    (?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:bearer\s+)?[^\s,;\]}]+)
    """
)


def redact_error(message: str, key: str = "") -> str:
    if key:
        for value in {key, quote(key, safe=""), quote_plus(key), json.dumps(key)[1:-1]}:
            message = message.replace(value, "***")
    return _CREDENTIAL.sub(r"\g<1>***", message)


class MekoMemory:
    """Use one agent-owned conversation as an exact, replayable workspace."""

    endpoint = "https://mcp.mekodata.ai/mcp"

    @classmethod
    @asynccontextmanager
    async def connect(cls, key, datapack_id):
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError:
            raise RuntimeError(
                "Install the optional MCP SDK with python3 -m pip install -r requirements-meko.txt"
            ) from None

        # The Meko MCP endpoint requires this User-Agent.
        headers = {"Authorization": f"Bearer {key}", "User-Agent": "meko-mcp-installer/1.0"}
        async with streamablehttp_client(cls.endpoint, headers=headers) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                memory = cls(session, datapack_id, key=key)
                yield memory

    def __init__(self, session, datapack_id, *, key=""):
        self.session = session
        self.scope = {"agent_id": "contextcon:mine-inspection", "datapack_id": datapack_id}
        self.conversation_id = None
        self._key = key

    async def _call(self, tool, **arguments):
        result = await self.session.call_tool(tool, {**self.scope, **arguments})
        payload = getattr(result, "structuredContent", None)
        if isinstance(payload, dict) and not (payload.get("error") or payload.get("detail")):
            payload = payload.get("result", payload)
        if payload is None or (result.isError and not payload):
            payload = "\n".join(
                block.text for block in getattr(result, "content", ()) if getattr(block, "text", None)
            )
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                detail = redact_error(payload, self._key)
                raise RuntimeError(f"Meko {tool} returned non-JSON content: {detail}") from None
        if isinstance(payload, dict):
            details = {
                field: payload[field] for field in ("error", "detail", "message")
                if payload.get(field)
            }
            if result.isError or details.keys() & {"error", "detail"}:
                detail = redact_error(json.dumps(details or payload), self._key)
                raise RuntimeError(f"Meko {tool} failed: {detail}")
        elif result.isError or isinstance(payload, str):
            detail = redact_error(str(payload), self._key)
            raise RuntimeError(f"Meko {tool} failed: {detail}")
        else:
            raise RuntimeError(f"Meko {tool} returned an unexpected response ({type(payload).__name__})")
        return payload

    async def start(self, conversation_id=None):
        if conversation_id:
            self.conversation_id = conversation_id
            return conversation_id
        payload = await self._call(
            "conversation_create", title="ContextCon synthetic mine inspection", session_id=str(uuid4())
        )
        self.conversation_id = payload.get("id")
        if not self.conversation_id:
            raise RuntimeError("Meko conversation_create returned no conversation ID")
        return self.conversation_id

    async def write(self, record):
        await self._call(
            "conversation_add_message",
            conversation_id=self.conversation_id,
            seed=record.id,
            input=f"Synthetic record {record.id} from {record.actor}",
            output=json.dumps(asdict(record)),
            reasoning=record.rationale,
        )

    async def read(self):
        records = {}
        limit = 20
        while True:
            offset = len(records)
            payload = await self._call(
                "conversation_get", conversation_id=self.conversation_id,
                include_messages=True, limit=limit, offset=offset,
            )
            try:
                messages = payload["messages"]
                if not isinstance(messages, list):
                    raise TypeError("messages must be a list")
                for message in messages:
                    record = Record.from_json(message["output"])
                    if record.id in records:
                        raise ValueError(f"duplicate record ID {record.id}")
                    records[record.id] = record
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                detail = redact_error(str(error), self._key)
                raise RuntimeError(f"Meko conversation_get response could not be decoded: {detail}") from None
            count = payload.get("message_count")
            if isinstance(count, int) and len(records) >= count:
                break
            if not messages:
                if isinstance(count, int):
                    raise RuntimeError("Meko conversation_get ended before the reported message count")
                break
            if count is None and len(messages) < limit:
                break
        return list(records.values())
