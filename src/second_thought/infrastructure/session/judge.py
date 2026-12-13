"""Worker-local verification and a rolling window of failed judge sign-ins."""

import hmac
from collections import deque
from hashlib import sha256
from math import ceil
from threading import Lock
from typing import Self

from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.ollama_chat import OllamaChat, OllamaChatError

_WINDOW = 600
_FAILURES = 5


class JudgeThrottled(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after


class JudgeSignIn:
    def __init__(self, login: str, password: str) -> None:
        self._login = sha256(login.encode()).digest()
        self._password = sha256(password.encode()).digest()
        self._failures: dict[str, deque[float]] = {}
        self._lock = Lock()

    @classmethod
    def configured(cls, settings: Settings) -> Self | None:
        password = settings.judge_password
        if not settings.judge_login or password is None or not password.get_secret_value():
            return None
        try:
            # The constructor validates the transport and key without making a request.
            OllamaChat(settings)
        except OllamaChatError:
            return None
        return cls(settings.judge_login, password.get_secret_value())

    def check(self, ip: str, login: str, password: str, *, now: float) -> bool:
        # Serialize the check and charge across different sessions on the same IP.
        with self._lock:
            failures = self._failures.get(ip, deque())
            while failures and failures[0] <= now - _WINDOW:
                failures.popleft()
            if len(failures) >= _FAILURES:
                raise JudgeThrottled(ceil(failures[0] + _WINDOW - now))
            login_ok = hmac.compare_digest(self._login, sha256(login.encode()).digest())
            password_ok = hmac.compare_digest(self._password, sha256(password.encode()).digest())
            if login_ok and password_ok:
                return True
            failures.append(now)
            self._failures[ip] = failures
            return False

    def reap(self, now: float) -> None:
        with self._lock:
            for ip, failures in list(self._failures.items()):
                if not failures or failures[-1] <= now - _WINDOW:
                    del self._failures[ip]
