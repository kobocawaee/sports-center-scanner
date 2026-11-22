"""掃碼結果的提示（蜂鳴器、LED 等）。

目前提供「執行一行指令」的做法：在 config.toml 的 [feedback] 填入成功／警告／失敗時要執行的指令，
例如之後寫好控制蜂鳴器的小程式，填 on_ok = "python3 tools/beep.py short" 即可接上。
指令在背景執行，不會拖慢掃碼；會收到環境變數 SCAN_STATE（ok／warn／fail）、SCAN_MEMBER_NO、SCAN_CODE。

不同板子控制 GPIO 的方式不同（樹莓派、Kneo Pi），所以先不寫死在程式裡；
要直接用 GPIO 時，新增一個有 notify(state, result) 方法的類別即可替換。
"""

from __future__ import annotations

import logging
import os
import subprocess

from .config import FeedbackConfig
from .modes import ScanResult

log = logging.getLogger(__name__)


class Feedback:
    def notify(self, state: str, result: ScanResult) -> None:  # pragma: no cover - 介面
        raise NotImplementedError


class NoFeedback(Feedback):
    def notify(self, state: str, result: ScanResult) -> None:
        pass


class CommandFeedback(Feedback):
    def __init__(self, cfg: FeedbackConfig, popen=subprocess.Popen):
        self.commands = {"ok": cfg.on_ok, "warn": cfg.on_warn, "fail": cfg.on_fail}
        self._popen = popen

    def notify(self, state: str, result: ScanResult) -> None:
        command = self.commands.get(state, "")
        if not command:
            return
        env = {**os.environ, "SCAN_STATE": state, "SCAN_MEMBER_NO": result.member_no, "SCAN_CODE": result.code}
        try:
            self._popen(command, shell=True, env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            log.warning("提示指令執行失敗（%s）：%s", state, e)


def make_feedback(cfg: FeedbackConfig) -> Feedback:
    if cfg.on_ok or cfg.on_warn or cfg.on_fail:
        return CommandFeedback(cfg)
    return NoFeedback()
