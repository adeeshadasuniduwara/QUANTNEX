import io
import json

import pytest

import quantnex_updater as up


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


SHA = "a" * 40


def _fake_urlopen(payload):
    def opener(request, timeout=None):
        return _Resp(json.dumps(payload).encode())
    return opener


def test_verified_valid_signature_is_accepted(monkeypatch):
    monkeypatch.setattr(up.urllib.request, "urlopen", _fake_urlopen(
        {"commit": {"verification": {"verified": True, "reason": "valid"}}}))
    assert up._commit_signature_verified(SHA) is True


@pytest.mark.parametrize("verification", [
    {"verified": False, "reason": "unsigned"},
    {"verified": True, "reason": "unknown_key"},
    {},
])
def test_unsigned_or_unknown_commits_are_rejected(monkeypatch, verification):
    monkeypatch.setattr(up.urllib.request, "urlopen", _fake_urlopen({"commit": {"verification": verification}}))
    assert up._commit_signature_verified(SHA) is False


def test_signed_updates_are_opt_in(monkeypatch):
    monkeypatch.delenv("QUANTNEX_UPDATE_REQUIRE_SIGNED", raising=False)
    assert up._require_signed_updates() is False
    monkeypatch.setenv("QUANTNEX_UPDATE_REQUIRE_SIGNED", "1")
    assert up._require_signed_updates() is True


def test_check_refuses_unsigned_latest_when_required(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANTNEX_UPDATE_REQUIRE_SIGNED", "1")
    monkeypatch.setattr(up, "_request_latest_commit_sha", lambda: SHA)
    monkeypatch.setattr(up, "_commit_signature_verified", lambda sha: False)
    with pytest.raises(up.UpdateError, match="not signed"):
        up.check_and_apply(tmp_path)
