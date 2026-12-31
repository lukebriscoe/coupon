"""An exhausted Odds API quota must skip the publish, not fail the build."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

import freeze


class FakeClient:
    def __init__(self, status: int):
        self.status = status

    def get(self, path, base_url):
        return SimpleNamespace(status_code=self.status, data=b"<html>oops</html>")


def test_render_flags_429_as_out_of_credits():
    with pytest.raises(freeze.OutOfCredits):
        freeze.render(FakeClient(429), "/", "/coupon")


def test_render_still_fails_on_other_errors():
    with pytest.raises(RuntimeError) as excinfo:
        freeze.render(FakeClient(502), "/", "/coupon")
    assert not isinstance(excinfo.value, freeze.OutOfCredits)


def test_main_skips_publish_when_out_of_credits(tmp_path, monkeypatch, capsys):
    def spent(*args, **kwargs):
        raise freeze.OutOfCredits("/ returned 429")

    github_output = tmp_path / "github_output"
    monkeypatch.setattr(freeze, "build", spent)
    monkeypatch.setenv("GITHUB_OUTPUT", str(github_output))
    monkeypatch.setattr(sys, "argv", ["freeze.py", "--output", str(tmp_path / "site")])

    assert freeze.main() == 0
    assert github_output.read_text() == "skip_publish=true\n"
    assert "::warning::" in capsys.readouterr().out
