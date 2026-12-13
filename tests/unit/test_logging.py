import json
import logging

from mia.logging_config import JsonFormatter


def test_json_formatter_includes_extras_and_exception():
    record = logging.LogRecord(
        "mia.test", logging.WARNING, __file__, 1, "hello %s", ("world",), None
    )
    record.request_id = "abc123"
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "WARNING"
    assert payload["logger"] == "mia.test"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "abc123"
    assert "ValueError: boom" in payload["exception"]
