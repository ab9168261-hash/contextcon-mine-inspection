"""Offline workflow and MCP adapter contract checks."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from demo import HISTORY, cli, inspect, maintain, run
from memory import LocalMemory, MekoMemory


class FakeMcpSession:
    """Mimic the documented response envelope without credentials or network."""

    def __init__(self, page_size=20):
        self.messages = []
        self.calls = []
        self.page_size = page_size

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if arguments["datapack_id"] != "fixture-datapack":
            raise AssertionError("Wrong datapack")
        if arguments["agent_id"] != "contextcon:mine-inspection":
            raise AssertionError("Wrong conversation owner")
        if name == "conversation_create":
            payload = {"id": "fixture-conversation"}
        elif arguments["conversation_id"] != "fixture-conversation":
            raise AssertionError("Wrong conversation")
        elif name == "conversation_add_message":
            self.messages.append({"output": arguments["output"]})
            payload = {"status": "accepted"}
        elif name == "conversation_get":
            start = arguments["offset"]
            stop = start + min(arguments["limit"], self.page_size)
            payload = {"messages": self.messages[start:stop], "message_count": len(self.messages)}
        else:
            raise AssertionError(name)
        return SimpleNamespace(isError=False, structuredContent={"result": json.dumps(payload)})


class DemoTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_workflow_and_provenance(self):
        memory = LocalMemory()
        output = StringIO()
        with redirect_stdout(output):
            await run(memory)
        records = {entry.id: entry for entry in await memory.read()}
        self.assertEqual(len(records), 5)
        self.assertIn("Reuse WO-042", records["DEC-101"].summary)
        self.assertIn("Rejected WO-099", records["DEC-101"].rationale)
        self.assertEqual(records["RPT-101"].sources, ("DEC-101", "OBS-101", "WO-042", "WO-099"))
        for record in records.values():
            self.assertTrue(all(source in records for source in record.sources))
        self.assertIn("Verified decision trace", output.getvalue())

    async def test_no_matching_history_routes_to_manual_review(self):
        memory = LocalMemory()
        await memory.write(HISTORY[1])
        observation = await inspect(memory)
        decision = await maintain(memory, observation.id)
        self.assertIn("manual review", decision.summary)
        self.assertEqual(decision.sources, ("OBS-101", "WO-099"))

    async def test_meko_workflow_with_mock_transport(self):
        session = FakeMcpSession()
        memory = MekoMemory(session, "fixture-datapack")
        await memory.start()
        with redirect_stdout(StringIO()):
            await run(memory)
        self.assertEqual(len(session.messages), 5)
        self.assertEqual((await memory.read())[-1].id, "RPT-101")

    async def test_meko_reuses_existing_conversation_without_rewriting_history(self):
        session = FakeMcpSession(page_size=2)
        first = MekoMemory(session, "fixture-datapack")
        conversation_id = await first.start()
        with redirect_stdout(StringIO()):
            await run(first)

        session.calls.clear()
        second = MekoMemory(session, "fixture-datapack")
        self.assertEqual(await second.start(conversation_id), conversation_id)
        output = StringIO()
        with redirect_stdout(output):
            await run(second)

        self.assertIn("Session 2 | Read back historical work orders: WO-042, WO-099", output.getvalue())
        self.assertNotIn("Wrote historical", output.getvalue())
        self.assertNotIn("conversation_create", [name for name, _ in session.calls])
        seeds = [args["seed"] for name, args in session.calls if name == "conversation_add_message"]
        self.assertEqual(seeds, ["OBS-102", "DEC-102", "RPT-102"])
        self.assertEqual(len(await second.read()), 8)

    async def test_meko_error_is_not_empty_memory(self):
        class FailingSession:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(isError=False, structuredContent={
                    "result": json.dumps({"error": "not_found", "detail": "Fixture error"})
                })

        memory = MekoMemory(FailingSession(), "fixture-datapack")
        with self.assertRaisesRegex(RuntimeError, "conversation_get.*not_found.*Fixture error"):
            await memory.read()

    async def test_meko_mcp_error_text_is_reported_with_credentials_redacted(self):
        fake_key = "fixture-only-value"
        response = {"error": "permission_denied", "detail": f"Access refused for {fake_key}",
                    "message": "Authorization: Bearer another-fixture-value"}
        session = FakeMcpSession()
        with patch.object(session, "call_tool", return_value=SimpleNamespace(
            isError=True, content=[SimpleNamespace(text=json.dumps(response))]
        )):
            memory = MekoMemory(session, "fixture-datapack", key=fake_key)
            with self.assertRaisesRegex(RuntimeError, "conversation_get.*permission_denied.*Access refused") as ctx:
                await memory.read()
        self.assertNotIn(fake_key, str(ctx.exception))
        self.assertNotIn("another-fixture-value", str(ctx.exception))

    async def test_meko_legacy_plain_text_error_is_reported(self):
        session = FakeMcpSession()
        with patch.object(session, "call_tool", return_value=SimpleNamespace(
            isError=False, structuredContent={"result": "Error: metadata must be valid JSON"}
        )):
            memory = MekoMemory(session, "fixture-datapack")
            with self.assertRaisesRegex(RuntimeError, "conversation_get.*metadata must be valid JSON"):
                await memory.read()


class CliTests(unittest.TestCase):
    def run_local(self, *args, check=True):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("demo.py")), "--local", *args],
            capture_output=True, text=True, check=check,
        )

    def test_local_store_reused_across_processes(self):
        with TemporaryDirectory() as directory:
            store = str(Path(directory) / "shared.sqlite3")
            first = self.run_local("--store", store).stdout
            with sqlite3.connect(store) as connection:
                archived, = connection.execute("SELECT body FROM records WHERE id = 'WO-042'").fetchone()
                payload = json.loads(archived)
                payload["summary"] = "Additional simulated review from the first session."
                connection.execute(
                    "UPDATE records SET body = ? WHERE id = 'WO-042'", (json.dumps(payload),)
                )
            second = self.run_local("--store", store).stdout
            with sqlite3.connect(store) as connection:
                by_id = dict(connection.execute("SELECT id, body FROM records"))

        self.assertIn("Session 1 | Wrote historical work orders: WO-042, WO-099", first)
        self.assertIn("Session 2 | Read back historical work orders: WO-042, WO-099", second)
        self.assertNotIn("Wrote historical", second)
        self.assertIn("Maintenance [DEC-102] Reuse WO-042. Additional simulated review", second)
        self.assertEqual(len(by_id), 8)
        self.assertIn("RPT-101", by_id)
        self.assertEqual(json.loads(by_id["WO-042"]), payload)
        self.assertEqual(json.loads(by_id["RPT-102"])["sources"], ["DEC-102", "OBS-102", "WO-042", "WO-099"])

    def test_local_reset_and_custom_case_parameters(self):
        with TemporaryDirectory() as directory:
            store = str(Path(directory) / "shared.sqlite3")
            self.run_local("--store", store)
            failed = self.run_local("--store", store, "--reset-store", "--reading", "6", check=False)
            self.assertEqual(failed.returncode, 1)
            self.assertIn("must exceed the demo threshold", failed.stderr)
            self.assertIn("Session 2 | Read back", self.run_local("--store", store).stdout)

            reset = self.run_local(
                "--store", store, "--reset-store", "--asset", "CV-SIM-09",
                "--reading", "8.5", "--threshold", "8", "--id-prefix", "FIELD",
            ).stdout
            with sqlite3.connect(store) as connection:
                ids = {id_ for id_, in connection.execute("SELECT id FROM records")}

        self.assertIn("Session 1 | Wrote", reset)
        self.assertIn("FIELD-OBS-101] Synthetic sensor reading 8.5 mm/s", reset)
        self.assertIn("demo threshold of 8.0 mm/s", reset)
        self.assertIn("FIELD-DEC-101] Reuse WO-099", reset)
        self.assertIn("Rejected WO-042", reset)
        self.assertEqual(ids, {"WO-042", "WO-099", "FIELD-OBS-101", "FIELD-DEC-101", "FIELD-RPT-101"})

    def test_cli_keeps_nested_causes_and_redacts_credentials(self):
        fake_key = "fixture-only-value"
        failure = ExceptionGroup("transport", [
            ExceptionGroup("session", [RuntimeError(f"Meko refused the request ({fake_key})")]),
            OSError("Connection closed"),
        ])
        with patch("demo.main", side_effect=failure), patch.dict("os.environ", {"MEKO_API_KEY": fake_key}):
            with self.assertRaises(SystemExit) as ctx:
                cli()
        message = str(ctx.exception)
        self.assertIn("Meko refused the request", message)
        self.assertIn("Connection closed", message)
        self.assertNotIn(fake_key, message)


if __name__ == "__main__":
    unittest.main()
