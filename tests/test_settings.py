import tomllib

import pytest

from scanner.config import Account, load_config
from scanner.settings_store import set_toml_values, update_config_file, write_env_file

BASE_TOML = """# 範本註解
[api]
base_url = "http://localhost:8000"

[scanner]
# 模式說明
mode = "entry"
venue_id = 4   # 健身房
dedupe_sec = 5

[camera]
source = 0
"""


def test_set_toml_values_keeps_comments_and_other_sections():
    out = set_toml_values(BASE_TOML, "scanner", {"mode": "course", "venue_id": 6})
    data = tomllib.loads(out)
    assert data["scanner"] == {"mode": "course", "venue_id": 6, "dedupe_sec": 5}
    assert data["camera"] == {"source": 0}
    assert "# 範本註解" in out and "# 模式說明" in out


def test_set_toml_values_adds_missing_key_and_section():
    out = set_toml_values(BASE_TOML, "scanner", {"member_no_pattern": "^M\\d{6}$"})
    assert tomllib.loads(out)["scanner"]["member_no_pattern"] == "^M\\d{6}$"
    out = set_toml_values(out, "agent", {"name": "健身房入口 \"A\""})
    assert tomllib.loads(out)["agent"]["name"] == '健身房入口 "A"'


def test_set_toml_values_does_not_touch_same_key_in_other_section():
    text = "[a]\nname = \"x\"\n\n[agent]\nname = \"old\"\n"
    data = tomllib.loads(set_toml_values(text, "agent", {"name": "new"}))
    assert data == {"a": {"name": "x"}, "agent": {"name": "new"}}


@pytest.fixture
def files(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(BASE_TOML, encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("SCANNER_USERNAME=demo_front_desk\nSCANNER_PASSWORD=Demo1234\nSCANNER_AGENT_TOKEN=secret\n",
                   encoding="utf-8")
    return cfg, env


def test_update_and_reload_roundtrip(files):
    cfg_path, env_path = files
    weird = 'p@ss "word" \\ with spaces #not-comment'
    update_config_file(cfg_path, "course", 6, "瑜伽教室外")
    write_env_file(env_path, [Account("coach_a", weird), Account("coach_b", "pw2")])
    cfg = load_config(cfg_path, env_path)
    assert (cfg.scanner.mode, cfg.scanner.venue_id, cfg.agent.name) == ("course", 6, "瑜伽教室外")
    assert cfg.api.accounts == [Account("coach_a", weird), Account("coach_b", "pw2")]
    assert cfg.agent.token == "secret"            # 管理密鑰保留


def test_fewer_accounts_removes_old_numbered_keys(files):
    cfg_path, env_path = files
    write_env_file(env_path, [Account("a", "1"), Account("b", "2"), Account("c", "3")])
    write_env_file(env_path, [Account("a", "1")])
    assert load_config(cfg_path, env_path).api.accounts == [Account("a", "1")]
    assert "SCANNER_USERNAME_2" not in env_path.read_text(encoding="utf-8")


def test_env_file_wins_over_stale_environment(files, monkeypatch):
    # 重新啟動時舊的環境變數還在，要以 .env 檔為準
    cfg_path, env_path = files
    monkeypatch.setenv("SCANNER_USERNAME", "old_user")
    monkeypatch.setenv("SCANNER_PASSWORD", "old_pw")
    assert load_config(cfg_path, env_path).api.accounts == [Account("demo_front_desk", "Demo1234")]


def test_missing_accounts_is_an_error(files):
    cfg_path, env_path = files
    env_path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="SCANNER_USERNAME"):
        load_config(cfg_path, env_path)
