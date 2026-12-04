"""OpenAI/DeepSeek-compatible LLM client with SQLite disk cache and strict budget circuit breaker."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .base import BaseLLMClient, BudgetExceededError, LLMResponse


def _load_dotenv_if_present(env_path: Path | None = None) -> None:
    path = env_path or Path(".env")
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class OpenAICompatClient(BaseLLMClient):
    """OpenAI-compatible chat completion client with persistent SQLite response cache."""

    is_mock: bool = False

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        cache_path: str | Path = "outputs/.llm_cache.sqlite",
        max_api_calls: int = 1000,
        max_usd: float = 5.0,
        input_price_per_1m: float = 0.27,
        output_price_per_1m: float = 1.10,
        timeout_s: float = 60.0,
    ) -> None:
        _load_dotenv_if_present()
        self.model = model or os.environ.get("MODEL_NAME") or "deepseek-chat"
        self.api_key = (
            api_key
            or os.environ.get("OPENAI_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY")
            or ""
        )
        self.base_url = (
            base_url
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.deepseek.com/v1"
        )
        if not self.api_key:
            raise ValueError(
                "Missing API key: set OPENAI_API_KEY or DEEPSEEK_API_KEY in environment or .env"
            )
        self.max_api_calls = max_api_calls
        self.max_usd = max_usd
        self.input_price_per_1m = input_price_per_1m
        self.output_price_per_1m = output_price_per_1m
        self.timeout_s = timeout_s

        self.api_calls_made = 0
        self.spent_usd = 0.0
        self.cache_hits = 0

        self.cache_path = Path(cache_path)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_cache()
        self._sdk_client = None

    def _init_cache(self) -> None:
        with closing(sqlite3.connect(self.cache_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    content TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def _cache_key(self, messages: list[dict[str, str]], temperature: float, max_tokens: int) -> str:
        payload = json.dumps(
            {
                "model": self.model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": messages,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _lookup_cache(self, key: str) -> LLMResponse | None:
        with closing(sqlite3.connect(self.cache_path)) as conn:
            row = conn.execute(
                "SELECT model, content, prompt_tokens, completion_tokens, total_tokens, cost_usd "
                "FROM llm_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        self.cache_hits += 1
        return LLMResponse(
            model=row[0],
            content=row[1],
            prompt_tokens=int(row[2]),
            completion_tokens=int(row[3]),
            total_tokens=int(row[4]),
            cost_usd=float(row[5]),
            cached=True,
            latency_ms=0.1,
        )

    def _store_cache(self, key: str, resp: LLMResponse) -> None:
        with closing(sqlite3.connect(self.cache_path)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO llm_cache
                (cache_key, model, content, prompt_tokens, completion_tokens, total_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    resp.model,
                    resp.content,
                    resp.prompt_tokens,
                    resp.completion_tokens,
                    resp.total_tokens,
                    resp.cost_usd,
                    time.time(),
                ),
            )
            conn.commit()

    def _get_client(self):
        if self._sdk_client is None:
            from openai import OpenAI

            self._sdk_client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout_s,
            )
        return self._sdk_client

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        key = self._cache_key(messages, temperature, max_tokens)
        cached = self._lookup_cache(key)
        if cached is not None:
            return cached

        if self.api_calls_made >= self.max_api_calls:
            raise BudgetExceededError(
                f"API call budget exhausted: {self.api_calls_made}/{self.max_api_calls}"
            )
        if self.spent_usd >= self.max_usd:
            raise BudgetExceededError(
                f"USD budget exhausted: ${self.spent_usd:.4f}/${self.max_usd:.4f}"
            )

        client = self._get_client()
        start = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                completion = client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                latency_ms = (time.perf_counter() - start) * 1000.0
                content = completion.choices[0].message.content or ""
                usage = completion.usage
                p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                t_tok = int(getattr(usage, "total_tokens", p_tok + c_tok) or (p_tok + c_tok))
                cost = (
                    p_tok * self.input_price_per_1m / 1_000_000.0
                    + c_tok * self.output_price_per_1m / 1_000_000.0
                )
                self.api_calls_made += 1
                self.spent_usd += cost
                resp = LLMResponse(
                    content=content,
                    model=self.model,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                    cost_usd=cost,
                    cached=False,
                    latency_ms=latency_ms,
                )
                self._store_cache(key, resp)
                return resp
            except Exception as exc:  # pragma: no cover - network path
                last_err = exc
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM completion failed after retries: {last_err}")
