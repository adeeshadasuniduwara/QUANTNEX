from app.telegram_alerts import (AlertLimiter, CATEGORIES, dump_settings, parse_settings,
                                 quota_message, redact, scanner_error_message)


def test_redacts_api_keys_and_bot_tokens():
    text = ("key sk-abcdefghijklmnop123 and AIzaSyD1234567890abcdefghijklmnopqrs "
            "bot 123456789:AAEabcdefghijklmnopqrstuvwxyz012345 token=secretvalue")
    out = redact(text)
    assert "sk-abcdefgh" not in out
    assert "AIzaSy" not in out
    assert "123456789:AA" not in out
    assert "secretvalue" not in out
    assert out.count("[redacted]") >= 4


def test_settings_defaults_and_unknown_keys():
    flags = parse_settings('{"SIGNAL": false, "NOPE": true, "LIFECYCLE": "yes"}')
    assert flags["SIGNAL"] is False
    assert flags["LIFECYCLE"] is CATEGORIES["LIFECYCLE"]["default"]
    assert "NOPE" not in flags
    assert parse_settings("not json") == {k: v["default"] for k, v in CATEGORIES.items()}


def test_settings_round_trip():
    flags = parse_settings(dump_settings({"SIGNAL": False}))
    assert flags["SIGNAL"] is False and flags["REPORT"] is True


def test_rate_limit_and_disabled_category():
    now = [0.0]
    limiter = AlertLimiter(clock=lambda: now[0])
    flags = parse_settings("{}")
    assert limiter.allow("SCANNER_ERROR", flags) is True
    assert limiter.allow("SCANNER_ERROR", flags) is False      # inside 900s window
    now[0] = 901.0
    assert limiter.allow("SCANNER_ERROR", flags) is True
    flags["SCANNER_ERROR"] = False
    assert limiter.allow("SCANNER_ERROR", flags) is False      # switched off
    assert limiter.allow("UNKNOWN", flags) is False


def test_messages_are_redacted_and_say_no_order():
    msg = scanner_error_message("XAUUSDT", "timeout sk-abcdefghijklmnop")
    assert "sk-abcdefghijklmnop" not in msg and "No order is placed." in msg
    qmsg = quota_message("OpenAI", "QUOTA_EXHAUSTED")
    assert "QUOTA_EXHAUSTED" in qmsg and "keys are never sent" in qmsg
