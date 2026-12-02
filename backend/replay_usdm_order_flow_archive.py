"""Run a research-only replay of the local Binance USDⓈ-M raw-event archive.

Run from the backend directory:
    python replay_usdm_order_flow_archive.py --symbol BTCUSDT \
      --start 2026-12-01T00:00:00Z --end 2026-12-02T00:00:00Z \
      --output exports/BTCUSDT-usdm-replay.json

The receive-time window is loaded from the local database. The replay is a
causal accounting diagnostic, not a live signal, backtest, execution simulator,
or proof that the archive contains every exchange event. No Binance request,
credential, account access, or order placement is performed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

from app.binance_usdm_order_flow_replay import (
    UsdmOrderFlowReplayError,
    replay_usdm_order_flow_events,
)
from app.database import SessionLocal
from app.order_flow_usdm_recorder import (
    MARKET_TYPE,
    load_usdm_market_events_by_receive_time,
)


MAX_REPLAY_EVENTS = 5000


class UsdmArchiveReplayCliError(ValueError):
    """Raised when a bounded local archive cannot be replayed safely."""


def _parse_utc(value: str, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise UsdmArchiveReplayCliError(
            f"{label} must be a timezone-aware ISO timestamp."
        )
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise UsdmArchiveReplayCliError(
            f"{label} must be a valid ISO timestamp."
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise UsdmArchiveReplayCliError(
            f"{label} must include a timezone (UTC is recommended)."
        )
    return parsed.astimezone(timezone.utc)


def parse_utc_range(start: str, end: str) -> tuple[int, int]:
    start_at = _parse_utc(start, "start")
    end_at = _parse_utc(end, "end")
    start_ms = int(start_at.timestamp() * 1000)
    end_ms = int(end_at.timestamp() * 1000)
    if end_ms <= start_ms:
        raise UsdmArchiveReplayCliError("end must be later than start.")
    return start_ms, end_ms


def _normalise_session_anchor(
    session_start_trade_id: int | None,
    session_date_utc: str | date | None,
) -> tuple[int | None, date | None]:
    if (session_start_trade_id is None) != (session_date_utc is None):
        raise UsdmArchiveReplayCliError(
            "UTC session replay requires both --session-start-trade-id and --session-date-utc."
        )
    if session_start_trade_id is None:
        return None, None
    if (
        isinstance(session_start_trade_id, bool)
        or not isinstance(session_start_trade_id, int)
        or session_start_trade_id < 0
    ):
        raise UsdmArchiveReplayCliError(
            "session start trade ID must be a non-negative integer."
        )
    if isinstance(session_date_utc, datetime):
        raise UsdmArchiveReplayCliError(
            "UTC session date must be a date, not datetime."
        )
    try:
        parsed_date = (
            session_date_utc
            if isinstance(session_date_utc, date)
            else date.fromisoformat(str(session_date_utc))
        )
    except (TypeError, ValueError):
        raise UsdmArchiveReplayCliError(
            "session date must use YYYY-MM-DD."
        ) from None
    if isinstance(session_date_utc, str) and parsed_date.isoformat() != session_date_utc:
        raise UsdmArchiveReplayCliError("session date must use YYYY-MM-DD.")
    return session_start_trade_id, parsed_date


def build_replay_document(
    symbol: str,
    start_ms: int,
    end_ms: int,
    loaded: dict[str, Any],
    *,
    session_start_trade_id: int | None = None,
    session_date_utc: str | date | None = None,
    replayed_at: datetime | None = None,
) -> dict[str, Any]:
    normalized_symbol = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{5,25}", normalized_symbol):
        raise UsdmArchiveReplayCliError(
            "A valid USDⓈ-M Futures symbol is required."
        )
    if any(
        isinstance(value, bool) or not isinstance(value, int)
        for value in (start_ms, end_ms)
    ):
        raise UsdmArchiveReplayCliError(
            "Archive receive-time bounds must be integer epoch milliseconds."
        )
    if start_ms <= 0 or end_ms <= start_ms:
        raise UsdmArchiveReplayCliError("Archive receive-time range is invalid.")
    if not isinstance(loaded, dict):
        raise UsdmArchiveReplayCliError(
            "USDⓈ-M archive loader returned an invalid result."
        )
    if loaded.get("time_basis") != "RECEIVED_AT_MS":
        raise UsdmArchiveReplayCliError(
            "USDⓈ-M replay requires a receive-time archive query."
        )
    if loaded.get("truncated") is not False:
        raise UsdmArchiveReplayCliError(
            "USDⓈ-M archive query is truncated or its truncation state is unknown; narrow the time window."
        )

    events = loaded.get("events")
    if not isinstance(events, list) or not events:
        raise UsdmArchiveReplayCliError(
            "No retained USDⓈ-M events were found in the requested receive-time window."
        )
    if len(events) > MAX_REPLAY_EVENTS:
        raise UsdmArchiveReplayCliError(
            f"USDⓈ-M replay is limited to {MAX_REPLAY_EVENTS} events."
        )
    total_count = loaded.get("total_count")
    returned_count = loaded.get("returned_count")
    if any(
        isinstance(value, bool) or not isinstance(value, int)
        for value in (total_count, returned_count)
    ) or total_count != len(events) or returned_count != len(events):
        raise UsdmArchiveReplayCliError(
            "USDⓈ-M archive count metadata does not match the returned event rows."
        )

    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise UsdmArchiveReplayCliError(
                f"USDⓈ-M archive event {index} is malformed."
            )
        received_at_ms = event.get("received_at_ms")
        if (
            isinstance(received_at_ms, bool)
            or not isinstance(received_at_ms, int)
            or not start_ms <= received_at_ms < end_ms
        ):
            raise UsdmArchiveReplayCliError(
                f"USDⓈ-M archive event {index} is outside the requested receive-time window."
            )
        if (
            event.get("market_type") != MARKET_TYPE
            or str(event.get("symbol") or "").strip().upper() != normalized_symbol
        ):
            raise UsdmArchiveReplayCliError(
                "USDⓈ-M archive contains a mixed market type or symbol."
            )

    anchor_id, anchor_date = _normalise_session_anchor(
        session_start_trade_id, session_date_utc
    )
    try:
        replay = replay_usdm_order_flow_events(
            normalized_symbol,
            events,
            session_start_trade_id=anchor_id,
            session_date_utc=anchor_date,
        )
    except UsdmOrderFlowReplayError as exc:
        raise UsdmArchiveReplayCliError(str(exc)) from exc

    event_counts = Counter(str(event.get("event_type") or "UNKNOWN") for event in events)
    sessions = sorted({
        str(event.get("stream_session_id") or "")
        for event in events
    })
    exported_source = replayed_at or datetime.now(timezone.utc)
    if exported_source.tzinfo is None or exported_source.utcoffset() is None:
        raise UsdmArchiveReplayCliError(
            "replayed_at must be timezone-aware."
        )
    exported = exported_source.astimezone(timezone.utc)

    return {
        "manifest": {
            "schema_version": 1,
            "market_type": MARKET_TYPE,
            "symbol": normalized_symbol,
            "time_basis": "RECEIVED_AT_MS",
            "requested_start_ms": start_ms,
            "requested_end_ms_exclusive": end_ms,
            "requested_start_utc": datetime.fromtimestamp(
                start_ms / 1000, timezone.utc
            ).isoformat(),
            "requested_end_utc_exclusive": datetime.fromtimestamp(
                end_ms / 1000, timezone.utc
            ).isoformat(),
            "replayed_at": exported.isoformat(),
            "event_count": len(events),
            "event_type_counts": dict(sorted(event_counts.items())),
            "stream_session_count": len(sessions),
            "stream_session_ids": sessions,
            "query_total_count": total_count,
            "query_returned_count": returned_count,
            "query_truncated": False,
            "archive_coverage_complete": False,
            "coverage_status": "BOUNDED_LOCAL_CAPTURE_NOT_PROVEN_COMPLETE",
            "session_anchor": (
                {
                    "first_trade_id": anchor_id,
                    "session_date_utc": anchor_date.isoformat(),
                }
                if anchor_id is not None and anchor_date is not None
                else None
            ),
            "limitations": [
                "A non-truncated database query does not prove that every exchange event was captured.",
                "Without an explicit UTC session anchor, CVD is seeded from the first retained trade and full-session delta is unavailable.",
                "Even with an anchor, session delta is complete only if the replay validates the entire contiguous trade-ID prefix.",
                "Aggressor-side delta is inferred from Binance aggTrade buyer-is-maker semantics, not consolidated quoted bid/ask executed volume.",
                "L2 is quoted depth and is valid only while the snapshot bridge and Futures pu sequence remain continuous.",
                "This replay contains no candles, historical execution quotes, fee tier, funding settlement, order fills or limit partial-fill model.",
                "Replay output is diagnostic only and is not connected to live signal eligibility.",
            ],
        },
        "replay": replay,
        "events": events,
    }


def write_replay_document_atomic(
    path: str | Path, document: dict[str, Any]
) -> Path:
    target = Path(path).expanduser()
    if target.exists():
        raise UsdmArchiveReplayCliError(
            "Destination already exists; choose a new output path to avoid overwriting local data."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=target.name + ".",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(document, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary_path, target)
        except FileExistsError:
            raise UsdmArchiveReplayCliError(
                "Destination already exists; choose a new output path to avoid overwriting local data."
            ) from None
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        return target
    except UsdmArchiveReplayCliError:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    except (OSError, TypeError, ValueError) as exc:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise UsdmArchiveReplayCliError(
            f"Could not write replay output safely: {type(exc).__name__}: {exc}"
        ) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbol", required=True, help="Active USDⓈ-M perpetual symbol, e.g. BTCUSDT"
    )
    parser.add_argument(
        "--start", required=True,
        help="Inclusive timezone-aware receive-time ISO timestamp",
    )
    parser.add_argument(
        "--end", required=True,
        help="Exclusive timezone-aware receive-time ISO timestamp",
    )
    parser.add_argument("--output", required=True, help="Destination JSON path")
    parser.add_argument(
        "--limit", type=int, default=MAX_REPLAY_EVENTS,
        help=f"Maximum events (1–{MAX_REPLAY_EVENTS})",
    )
    parser.add_argument(
        "--session-start-trade-id", type=int,
        help="Optional first USDⓈ-M aggTrade ID at UTC session start",
    )
    parser.add_argument(
        "--session-date-utc",
        help="UTC date for the supplied session-start trade ID (YYYY-MM-DD)",
    )
    args = parser.parse_args(argv)

    try:
        if isinstance(args.limit, bool) or not 1 <= args.limit <= MAX_REPLAY_EVENTS:
            raise UsdmArchiveReplayCliError(
                f"limit must be between 1 and {MAX_REPLAY_EVENTS}."
            )
        start_ms, end_ms = parse_utc_range(args.start, args.end)
        anchor_id, anchor_date = _normalise_session_anchor(
            args.session_start_trade_id, args.session_date_utc
        )
        normalized_symbol = args.symbol.strip().upper()
        db = SessionLocal()
        try:
            loaded = load_usdm_market_events_by_receive_time(
                db, normalized_symbol, start_ms, end_ms, limit=args.limit
            )
        finally:
            db.close()
        document = build_replay_document(
            normalized_symbol,
            start_ms,
            end_ms,
            loaded,
            session_start_trade_id=anchor_id,
            session_date_utc=anchor_date,
        )
        output = write_replay_document_atomic(args.output, document)
    except UsdmArchiveReplayCliError as exc:
        print(
            f"[USD-M REPLAY ERROR] {type(exc).__name__}: {str(exc)[:240]}",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:
        print(
            f"[USD-M REPLAY ERROR] {type(exc).__name__}: local database read/replay failed; "
            "check DATABASE_URL, archive retention, table availability and the requested time range.",
            file=sys.stderr,
        )
        return 2

    manifest = document["manifest"]
    replay = document["replay"]
    print(
        f"[USD-M REPLAY COMPLETE] {manifest['symbol']} | "
        f"events={manifest['event_count']} | "
        f"trades={replay['trade_count']} | "
        f"trade_integrity={replay['trade_integrity']} | "
        f"cvd_status={replay['cvd_status']} | "
        f"session_delta_complete={replay['session_delta_coverage_complete']} | "
        f"depth_sequence_valid={replay['depth']['sequence_valid']} | "
        f"coverage={manifest['coverage_status']} | output={output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
