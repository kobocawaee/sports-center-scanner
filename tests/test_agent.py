import time

import pytest
import requests

from scanner.agent import Agent, Runtime
from scanner.config import Account, load_config
from scanner.modes import ScanResult, SetupError
from scanner.scanlog import ScanLog
from scanner.stream import StreamServer

TOKEN = "test-token"

CONFIG = """[api]
base_url = "http://main"

[scanner]
mode = "entry"
venue_id = 4
"""


class FakeHealth:
    status_code = 200


@pytest.fixture
def setup(tmp_path):
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(CONFIG, encoding="utf-8")
    env_path = tmp_path / ".env"
    env_path.write_text(f"SCANNER_USERNAME=front\nSCANNER_PASSWORD=pw1\nSCANNER_AGENT_TOKEN={TOKEN}\n",
                        encoding="utf-8")
    cfg = load_config(cfg_path, env_path)
    log = ScanLog(tmp_path / "s.sqlite3")
    runtime = Runtime(venue_name="健身房")
    validated = []

    def validate(trial_cfg, clients):
        validated.append((trial_cfg.scanner.mode, trial_cfg.scanner.venue_id,
                          [(a.username, a.password) for a in trial_cfg.api.accounts]))
        if trial_cfg.scanner.venue_id == 99:
            raise SetupError("venue_id=99 不是教室")
        if trial_cfg.scanner.venue_id == 98:
            return None   # 連不到主系統
        return {4: "健身房", 6: "瑜伽教室"}.get(trial_cfg.scanner.venue_id, "某場地")

    agent = Agent(cfg, str(cfg_path), str(env_path), runtime, log, make_clients=lambda c: [], validate_setup=validate,
                  http_get=lambda url, timeout: FakeHealth())
    server = StreamServer(0, lambda: {"state": "idle"}, host="127.0.0.1", agent=agent)
    server.start()
    base = f"http://127.0.0.1:{server._httpd.server_address[1]}"
    yield base, agent, cfg_path, env_path, validated, runtime, log
    server.stop()
    log.close()


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def test_requires_token(setup):
    base, agent, *_ = setup
    assert requests.get(base + "/api/status").status_code == 401
    assert requests.get(base + "/api/status", headers=auth("wrong")).status_code == 401
    agent.cfg.agent.token = ""
    r = requests.get(base + "/api/status", headers=auth())
    assert r.status_code == 503 and "SCANNER_AGENT_TOKEN" in r.json()["error"]


def test_public_page_still_works(setup):
    base, *_ = setup
    assert requests.get(base + "/status.json").json() == {"state": "idle"}


def test_status_and_config_hide_passwords(setup):
    base, *_ = setup
    st = requests.get(base + "/api/status", headers=auth()).json()
    assert (st["mode"], st["mode_label"], st["venue_name"]) == ("entry", "入場", "健身房")
    assert st["main_system"] == {"url": "http://main", "ok": True}
    assert st["accounts"] == ["front"]
    conf = requests.get(base + "/api/config", headers=auth()).json()
    assert conf["accounts"] == [{"username": "front"}]
    assert "pw1" not in str(st) + str(conf)


def test_put_config_validates_writes_and_restarts(setup):
    base, agent, cfg_path, env_path, validated, runtime, _ = setup
    body = {"mode": "course", "venue_id": 6, "name": "瑜伽教室外",
            "accounts": [{"username": "coach_a", "password": "a1"}, {"username": "coach_b", "password": "b1"}]}
    r = requests.put(base + "/api/config", json=body, headers=auth())
    assert r.status_code == 200, r.text
    assert "瑜伽教室" in r.json()["message"]
    assert validated[-1] == ("course", 6, [("coach_a", "a1"), ("coach_b", "b1")])
    cfg = load_config(cfg_path, env_path)
    assert (cfg.scanner.mode, cfg.scanner.venue_id, cfg.agent.name) == ("course", 6, "瑜伽教室外")
    assert cfg.api.accounts == [Account("coach_a", "a1"), Account("coach_b", "b1")]
    assert cfg.agent.token == TOKEN
    assert runtime.restart.wait(2)


def test_blank_password_keeps_existing(setup):
    base, agent, cfg_path, env_path, validated, *_ = setup
    r = requests.put(base + "/api/config", headers=auth(),
                     json={"mode": "exit", "venue_id": 4, "accounts": [{"username": "front", "password": ""}]})
    assert r.status_code == 200, r.text
    assert validated[-1][2] == [("front", "pw1")]


@pytest.mark.parametrize("body,status,msg", [
    ({"mode": "fly", "venue_id": 4, "accounts": [{"username": "a", "password": "b"}]}, 400, "模式"),
    ({"mode": "entry", "venue_id": "4", "accounts": [{"username": "a", "password": "b"}]}, 400, "場地"),
    ({"mode": "entry", "venue_id": 4, "accounts": []}, 400, "至少"),
    ({"mode": "entry", "venue_id": 4, "accounts": [{"username": "a", "password": "1"},
                                                  {"username": "b", "password": "2"}]}, 400, "一組"),
    ({"mode": "course", "venue_id": 6, "accounts": [{"username": "a", "password": "1"},
                                                   {"username": "a", "password": "2"}]}, 400, "重複"),
    ({"mode": "entry", "venue_id": 4, "accounts": [{"username": "newbie", "password": ""}]}, 400, "需要輸入密碼"),
    ({"mode": "course", "venue_id": 99, "accounts": [{"username": "a", "password": "1"}]}, 400, "不是教室"),
    ({"mode": "entry", "venue_id": 98, "accounts": [{"username": "a", "password": "1"}]}, 502, "連不到主系統"),
])
def test_put_config_rejects_and_leaves_files(setup, body, status, msg):
    base, agent, cfg_path, env_path, validated, runtime, _ = setup
    before = (cfg_path.read_text(encoding="utf-8"), env_path.read_text(encoding="utf-8"))
    r = requests.put(base + "/api/config", json=body, headers=auth())
    assert r.status_code == status
    assert msg in r.json()["error"]
    assert (cfg_path.read_text(encoding="utf-8"), env_path.read_text(encoding="utf-8")) == before
    time.sleep(0.6)
    assert not runtime.restart.is_set()


def test_bad_json(setup):
    base, *_ = setup
    r = requests.put(base + "/api/config", data=b"{oops", headers=auth())
    assert r.status_code == 400


def test_scans_endpoint(setup):
    base, agent, *_, log = setup
    log.add(ScanResult(True, "王小明 歡迎入場", "", "M000001"), "entry", 4, "健身房")
    log.add(ScanResult(False, "沒有可用的票券", "", "M000002", "NO_VALID_TICKET"), "entry", 4, "健身房")
    items = requests.get(base + "/api/scans?member_no=M000002", headers=auth()).json()["items"]
    assert [i["code"] for i in items] == ["NO_VALID_TICKET"]
    st = requests.get(base + "/api/status", headers=auth()).json()
    assert st["last_scan"]["member_no"] == "M000002"


def test_restart_endpoint(setup):
    base, agent, *_, runtime, _ = setup
    assert requests.post(base + "/api/restart", headers=auth()).status_code == 200
    assert runtime.restart.wait(2)
