"""ContextCon submission demo. All observations and work orders are synthetic."""

import argparse
import asyncio
from dataclasses import dataclass
import math
import os
from pathlib import Path

from memory import LocalMemory, MekoMemory, Record, SharedMemory, SqliteMemory, redact_error


@dataclass(frozen=True)
class DemoConfig:
    asset: str = "CV-SIM-07"
    reading: float = 9.1
    threshold: float = 7.0
    id_prefix: str = ""


DEFAULT_CONFIG = DemoConfig()
OBS_PREFIX, DEC_PREFIX, RPT_PREFIX = "OBS", "DEC", "RPT"
FIRST_CASE_NUMBER = 101
VIBRATION_SIGNAL = "vibration-high"
CLOSED_WORK_ORDER = "closed work order"

HISTORY = (
    Record("WO-042", "Fixture", CLOSED_WORK_ORDER, DEFAULT_CONFIG.asset, VIBRATION_SIGNAL,
           "Vibration-review checklist used and closure confirmed by a simulated technician.",
           "Synthetic archive entry dated 2026-08-14."),
    Record("WO-099", "Fixture", CLOSED_WORK_ORDER, "CV-SIM-09", VIBRATION_SIGNAL,
           "Archived review for a different asset.", "Synthetic comparison case."),
)


async def inspect(
    memory: SharedMemory, config: DemoConfig = DEFAULT_CONFIG,
    observation_id: str = f"{OBS_PREFIX}-{FIRST_CASE_NUMBER}",
) -> Record:
    if config.reading <= config.threshold:
        raise RuntimeError(
            f"The synthetic reading ({config.reading:g} mm/s) must exceed "
            f"the demo threshold ({config.threshold:g} mm/s) to trigger an anomaly"
        )
    observation = Record(
        observation_id, "Inspection Agent", "anomaly", config.asset, VIBRATION_SIGNAL,
        f"Synthetic sensor reading {config.reading} mm/s exceeded the demo threshold of "
        f"{config.threshold} mm/s.",
        "The demo threshold rule opened an anomaly.",
    )
    await memory.write(observation)
    return observation


async def maintain(
    memory: SharedMemory, observation_id: str,
    decision_id: str = f"{DEC_PREFIX}-{FIRST_CASE_NUMBER}",
) -> Record:
    records = await memory.read()
    by_id = {record.id: record for record in records}
    observation = by_id[observation_id]
    candidates = sorted(
        (record for record in records if record.kind == CLOSED_WORK_ORDER
         and record.signal == observation.signal),
        key=lambda record: record.id,
    )
    matches = [record for record in candidates if record.asset == observation.asset]
    rejected = ", ".join(record.id for record in candidates if record.asset != observation.asset)
    if len(matches) == 1:
        historical = matches[0]
        summary = f"Reuse {historical.id}. {historical.summary} Current case awaits technician review."
        rationale = "The closed work order matches both asset ID and anomaly type."
        sources = (observation.id, historical.id)
    else:
        summary = "Route to a technician for manual review. No checklist selected."
        rationale = "Reuse requires exactly one closed work order matching asset ID and anomaly type."
        sources = (observation.id, *(record.id for record in matches))
    if rejected:
        rationale += f" Rejected {rejected} because its asset ID differs."
        sources += tuple(record.id for record in candidates if record.asset != observation.asset)

    decision = Record(
        decision_id, "Maintenance Agent", "decision", observation.asset, observation.signal,
        summary, rationale, sources,
    )
    await memory.write(decision)
    return decision


async def report(
    memory: SharedMemory, decision_id: str,
    report_id: str = f"{RPT_PREFIX}-{FIRST_CASE_NUMBER}",
) -> Record:
    by_id = {record.id: record for record in await memory.read()}
    decision = by_id[decision_id]
    if not decision.sources or any(source not in by_id for source in decision.sources):
        raise RuntimeError("Decision evidence is missing from shared memory")
    observation = by_id[decision.sources[0]]
    document = Record(
        report_id, "Reporting Agent", "report", observation.asset, observation.signal,
        f"Shift report for {observation.asset}. {observation.summary} {decision.summary}",
        "The shift report uses the recorded observation and maintenance decision.",
        (decision.id, *decision.sources),
    )
    await memory.write(document)
    return document


async def run(memory: SharedMemory, config: DemoConfig = DEFAULT_CONFIG) -> None:
    previous = await memory.read()
    used_ids = {record.id for record in previous}
    session_number = 1 + sum(record.kind == "anomaly" for record in previous)
    recalled = [record for record in previous if record.kind == CLOSED_WORK_ORDER]
    written = [record for record in HISTORY if record.id not in used_ids]
    for prior in written:
        await memory.write(prior)
    if written:
        print(f"Session {session_number} | Wrote historical work orders: {', '.join(r.id for r in written)}")
    if recalled:
        print(f"Session {session_number} | Read back historical work orders: {', '.join(r.id for r in recalled)}")

    prefix = f"{config.id_prefix}-" if config.id_prefix else ""
    case_number = FIRST_CASE_NUMBER
    while True:
        observation_id, decision_id, report_id = (
            f"{prefix}{kind}-{case_number}" for kind in (OBS_PREFIX, DEC_PREFIX, RPT_PREFIX)
        )
        if used_ids.isdisjoint((observation_id, decision_id, report_id)):
            break
        case_number += 1

    observation = await inspect(memory, config, observation_id)
    print(f"1. Inspection [{observation.id}] {observation.summary}")
    decision = await maintain(memory, observation.id, decision_id)
    print(f"2. Maintenance [{decision.id}] {decision.summary}")
    document = await report(memory, decision.id, report_id)
    print(f"3. Reporting [{document.id}] {document.summary}")
    print(f"   References: {', '.join(document.sources)}")

    replay = {record.id: record for record in await memory.read()}
    expected = (*sorted((*recalled, *written), key=lambda record: record.id), observation, decision, document)
    mismatches = [record.id for record in expected if replay.get(record.id) != record]
    if mismatches:
        raise RuntimeError(f"Audit replay could not verify records: {', '.join(mismatches)}")
    print("\n4. Verified decision trace (read back from shared context)")
    for record in expected:
        entry = replay[record.id]
        print(f"   {entry.id} | {entry.actor} | {entry.kind} | {entry.rationale}")
        print(f"      Result: {entry.summary} | Sources: {', '.join(entry.sources) or 'fixture/input'}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Use offline memory even if a key is set")
    parser.add_argument("--store", type=Path, help="Persist local records in this SQLite file")
    parser.add_argument("--reset-store", action="store_true", help="Clear demo records in --store before running")
    parser.add_argument("--asset", default=DEFAULT_CONFIG.asset, help="Synthetic asset ID")
    parser.add_argument("--reading", type=float, default=DEFAULT_CONFIG.reading, help="Synthetic reading in mm/s")
    parser.add_argument("--threshold", type=float, default=DEFAULT_CONFIG.threshold, help="Demo threshold in mm/s")
    parser.add_argument("--id-prefix", default=DEFAULT_CONFIG.id_prefix, help="Optional prefix for new case record IDs")
    args = parser.parse_args()
    if args.reset_store and args.store is None:
        parser.error("--reset-store requires --store")
    if not (math.isfinite(args.reading) and math.isfinite(args.threshold)):
        parser.error("--reading and --threshold must be finite")
    config = DemoConfig(args.asset, args.reading, args.threshold, args.id_prefix)
    key = "" if args.local else os.environ.get("MEKO_API_KEY", "").strip()
    if not key:
        if args.store is None:
            print("ContextCon | Synthetic mine inspection | Local shared memory\n")
            await run(LocalMemory(), config)
        else:
            print(f"ContextCon | Synthetic mine inspection | Local SQLite store {args.store}\n")
            with SqliteMemory.open(args.store, reset=args.reset_store) as memory:
                await run(memory, config)
        return

    if args.store is not None:
        parser.error("--store is only for local mode. Add --local to use it.")
    datapack = os.environ.get("MEKO_DATAPACK_ID", "").strip()
    if not datapack:
        raise RuntimeError("Set MEKO_DATAPACK_ID to the UUID of a synthetic demo datapack")
    existing_id = os.environ.get("MEKO_CONVERSATION_ID", "").strip()
    async with MekoMemory.connect(key, datapack) as memory:
        conversation_id = await memory.start(existing_id)
        action = "Resuming" if existing_id else "Created"
        print(f"ContextCon | Synthetic mine inspection | {action} Meko conversation {conversation_id}\n")
        await run(memory, config)


def describe_error(error: BaseException) -> str:
    if isinstance(error, BaseExceptionGroup):
        return "\n".join(describe_error(nested) for nested in error.exceptions)
    return f"{type(error).__name__}: {error}"


def cli() -> None:
    try:
        asyncio.run(main())
    except Exception as error:
        key = os.environ.get("MEKO_API_KEY", "").strip()
        description = redact_error(describe_error(error), key)
        raise SystemExit(f"Demo failed: {description}") from None


if __name__ == "__main__":
    cli()
