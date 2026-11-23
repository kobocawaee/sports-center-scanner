import subprocess

from scanner import display


def test_fontconfig_fallback_finds_droid_font(tmp_path, monkeypatch):
    font = tmp_path / "DroidSansFallbackFull.ttf"
    font.write_bytes(b"")
    out = f"{font}:\n/nonexistent/x.pcf.gz:\n"
    monkeypatch.setattr(display.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out, stderr=""))
    assert display.fontconfig_chinese_font() == str(font)


def test_fontconfig_missing_returns_none(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("fc-list")

    monkeypatch.setattr(display.subprocess, "run", missing)
    assert display.fontconfig_chinese_font() is None
