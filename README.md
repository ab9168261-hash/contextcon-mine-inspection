# Mine Inspection with Shared Agent Memory

**ContextCon · Best Auditability / Agentic Support**

Three simulated agents carry an inspection anomaly through maintenance review and shift reporting. Each handoff goes through shared context. An auditor can follow stable record IDs from the report to the maintenance decision, the original sensor observation, and the work orders the decision considered.

## Run the demo

Python 3.11+ is required. The offline demo uses the standard library and runs without network access or spending.

```sh
python3 demo.py --local
```

The run prints the anomaly `OBS-101`, maintenance decision `DEC-101`, shift report `RPT-101`, and a five-record decision trace verified by reading it back from shared context.

- **Inspection Agent** records a simulated 9.1 mm/s reading against the fixture threshold of 7.0 mm/s.
- **Maintenance Agent** recalls two seeded closed work orders. It selects `WO-042` because the asset and anomaly type match. It records why it rejected `WO-099` and leaves the current case awaiting technician review.
- **Reporting Agent** reads the observation and decision from shared context. The shift report cites both records and the historical evidence. The workflow reads back the complete fixture and decision trail before declaring it verified.

All data is synthetic. The agents are deterministic Python roles. The workflow runs without an LLM, equipment integration, or customer contact. Without `--store`, local memory lasts for one process.

### Reuse memory across two local sessions

Run these commands from the project directory. Each Python invocation starts a separate process.

```sh
store_dir="$(mktemp -d)"
python3 demo.py --local --store "$store_dir/mine-demo.sqlite3"
python3 demo.py --local --store "$store_dir/mine-demo.sqlite3"
```

The first run prints `Session 1 | Wrote historical work orders` and records case `101`. The second prints `Session 2 | Read back historical work orders`, leaves both archived work orders untouched, and writes case `102`. It reuses `WO-042`, explains why it excluded `WO-099`, and verifies the new report's references by reading the store again.

To clear previous demo records and rerun from session 1, use `python3 demo.py --local --store "$store_dir/mine-demo.sqlite3" --reset-store`. Keep the `.sqlite3` suffix for stores inside the repo so Git ignores them. The CLI also accepts `--asset`, `--reading`, `--threshold`, and `--id-prefix`. For example, this run selects `WO-099` and produces `FIELD-OBS-101`.

```sh
python3 demo.py --local --asset CV-SIM-09 --reading 8.5 --threshold 8 --id-prefix FIELD
```

## Meko Cloud adapter

Cloud mode stores the exact records as turns in one Meko conversation. The three roles share the conversation owner `contextcon:mine-inspection` for MCP routing and identify their individual role in each record.

To run the cloud CLI directly, configure `MEKO_API_KEY`, `MEKO_DATAPACK_ID` for an existing synthetic-only demo datapack, read and write access to that datapack, and connectivity to Meko's MCP service. Inject the key into the process environment through a secure prompt or a secret manager. Keep it out of chat, source files, shell history, logs, and Git. Use existing free quota for a zero-cost cloud run.

```sh
python3 -m pip install -r requirements-meko.txt
unset MEKO_CONVERSATION_ID
python3 demo.py
MEKO_CONVERSATION_ID='<conversation ID printed above>' python3 demo.py
```

The first cloud run creates a conversation and prints its ID. The second opens that conversation using the same datapack and owner, reads the existing history, and adds a new case without creating another conversation. Without an API key or with `--local`, the demo runs offline. In cloud mode, MCP failures surface the available server diagnostics with credentials redacted.

**An independent MCP client verified Meko Cloud conversation writes and cross-session readback on 2026-12-27.** The run used datapack `meko_default_datapack` and conversation `dd7687610f384c6ea14f5a53614f3dc8`. Session 1 wrote `OBS-101`, `DEC-101`, and `RPT-101`. Session 2 read back those records without rewriting them and appended `RPT-102`. The final conversation reported `message_count=4`. The run used synthetic data and incurred zero cash cost.

Local cross-session reuse passed with SQLite. Offline MCP protocol simulation tests cover conversation reuse, paginated reads, and error propagation in the CLI adapter. [Meko Cloud portal](https://cloud.mekodata.ai/) · [Meko MCP reference](https://docs.mekodata.ai/reference/mcp-server/) · [Upstream API and envelope](https://github.com/yugabyte/meko/blob/main/src/meko/docs/api.md)

## Self-check

```sh
python3 -m unittest -v
```

The [demo video](demo-video.mp4) is complete and runs 3 minutes 22 seconds.

## GitHub skills and references

- Meko's `meko-mcp-tools` skill informed reuse of the original conversation owner and datapack, read-back verification, and propagation of service errors. [Skill](https://github.com/yugabyte/meko-skills/blob/main/skills/meko-mcp-tools/SKILL.md)
- Tigerless Labs' `agent-memory` skill informed provenance pointers and keeping unrelated evidence in separate records. [Skill](https://github.com/tigerless-labs/agent-memory/blob/main/skills/agent-memory/SKILL.md)
- Yugabyte's Strands example informed the hosted MCP transport and conversation-based audit trail. [Sample repository](https://github.com/YugabyteDB-Samples/meko-agent-strands-sample)

The skills were reviewed as design references. Running the demo requires no skill installation or capture hooks. [中文说明](README.zh-CN.md)
