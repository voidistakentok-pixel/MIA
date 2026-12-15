"""Command-line parser, JSON output and error mapping. No database and no network."""

import argparse
import json
from datetime import date, timedelta

import pytest

import mia.cli as cli
from mia.cli import _COMMANDS, _emit, build_parser


def _subcommands() -> set[str]:
    parser = build_parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return set(action.choices)


def test_every_parsed_command_has_a_handler():
    assert _subcommands() == set(_COMMANDS)


def test_sources_and_runs_defaults():
    parser = build_parser()
    assert parser.parse_args(["sources"]).command == "sources"
    args = parser.parse_args(["runs"])
    assert args.source is None and args.limit == 20
    args = parser.parse_args(["runs", "--source", "ALPACA", "--limit", "3"])
    assert (args.source, args.limit) == ("ALPACA", 3)


def test_ingest_takes_a_registered_source_and_date_range():
    parser = build_parser()
    args = parser.parse_args(
        ["ingest", "FRED", "--start", "2024-01-02", "--end", "2024-06-30", "--targets", "A, B"]
    )
    assert args.source == "FRED"
    assert args.start == date(2024, 1, 2)
    assert args.end == date(2024, 6, 30)
    assert args.targets == "A, B"


def test_ingest_defaults_to_the_last_year():
    args = build_parser().parse_args(["ingest", "FRED"])
    assert args.end - args.start == timedelta(days=365)
    assert args.targets == ""


def test_ingest_rejects_an_unknown_source_and_a_malformed_date():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["ingest", "NOT_A_SOURCE"])
    with pytest.raises(SystemExit):
        parser.parse_args(["ingest", "FRED", "--start", "02/01/2024"])


def test_schedule_requires_the_run_action():
    parser = build_parser()
    assert parser.parse_args(["schedule", "run", "--once"]).once is True
    assert parser.parse_args(["schedule", "run"]).once is False
    with pytest.raises(SystemExit):
        parser.parse_args(["schedule", "stop"])


def test_forecast_and_research_accept_only_run_or_list():
    parser = build_parser()
    for command in ("forecast", "research"):
        assert parser.parse_args([command, "list"]).action == "list"
        with pytest.raises(SystemExit):
            parser.parse_args([command, "delete"])


def test_agents_ask_takes_an_optional_known_at_timestamp():
    parser = build_parser()
    args = parser.parse_args(["agents", "ask", "what changed?", "--known-at", "2026-01-02T09:30"])
    assert args.question == "what changed?"
    assert args.known_at == "2026-01-02T09:30"
    assert parser.parse_args(["agents", "list"]).known_at is None


def test_autonomous_show_takes_a_run_id():
    args = build_parser().parse_args(["autonomous", "show", "abc"])
    assert args.action == "show" and args.run_id == "abc"


def test_replay_requires_a_run_id():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["replay"])


def test_unknown_command_is_rejected():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["launch-missiles"])


def test_emit_writes_pretty_json_and_stringifies_dates(capsys):
    _emit({"when": date(2026, 1, 2), "n": 3})
    out = capsys.readouterr().out
    assert json.loads(out) == {"when": "2026-01-02", "n": 3}
    assert out.endswith("\n")


def test_main_reports_operational_errors_without_a_traceback(monkeypatch, capsys):
    async def boom(argv):
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(cli, "_main_async", boom)
    with pytest.raises(SystemExit) as exc:
        cli.main(["sources"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert err.strip() == "error: RuntimeError: database unreachable"


def test_main_passes_an_explicit_exit_code_through(monkeypatch):
    async def fail(argv):
        return 4

    monkeypatch.setattr(cli, "_main_async", fail)
    with pytest.raises(SystemExit) as exc:
        cli.main(["sources"])
    assert exc.value.code == 4


def test_main_passes_system_exit_through_unchanged(monkeypatch):
    async def refuse(argv):
        raise SystemExit("error: agents show needs a run_id")

    monkeypatch.setattr(cli, "_main_async", refuse)
    with pytest.raises(SystemExit) as exc:
        cli.main(["agents", "show"])
    assert exc.value.code == "error: agents show needs a run_id"
