from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def _configured_url(name: str) -> str | None:
    value = os.getenv(name, "").strip().rstrip("/")
    if not value:
        return None
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{name} должен содержать HTTP(S) URL.")
    return value


class ObservabilityTools:
    def __init__(self) -> None:
        self.prometheus_url = _configured_url("PROMETHEUS_URL")
        self.loki_url = _configured_url("LOKI_URL")
        self.timeout = max(1, min(int(os.getenv("OBSERVABILITY_TIMEOUT_SECONDS", "10")), 30))

    @property
    def configured(self) -> dict[str, bool]:
        return {"prometheus": bool(self.prometheus_url), "loki": bool(self.loki_url)}

    def _get_json(self, url: str, token_name: str) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        token = os.getenv(token_name, "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise RuntimeError("Ответ источника наблюдаемости превышает лимит 2 МБ.")
                payload = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} при запросе к источнику наблюдаемости.") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Не удалось получить данные из источника наблюдаемости: {exc}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Источник наблюдаемости вернул неожиданный формат ответа.")
        return payload

    @staticmethod
    def _range_minutes(value: int) -> int:
        if not 1 <= value <= 60:
            raise ValueError("Интервал расследования должен быть от 1 до 60 минут.")
        return value

    def query_prometheus(self, query: str, range_minutes: int = 15, step_seconds: int = 30) -> dict[str, Any]:
        if not self.prometheus_url:
            raise RuntimeError("Prometheus не настроен: задайте PROMETHEUS_URL.")
        if not query.strip() or len(query) > 2000:
            raise ValueError("PromQL-запрос должен содержать от 1 до 2000 символов.")
        minutes = self._range_minutes(range_minutes)
        if not 5 <= step_seconds <= 300:
            raise ValueError("Шаг Prometheus должен быть от 5 до 300 секунд.")
        end = time.time()
        params = urllib.parse.urlencode({
            "query": query,
            "start": end - minutes * 60,
            "end": end,
            "step": f"{step_seconds}s",
        })
        payload = self._get_json(
            f"{self.prometheus_url}/api/v1/query_range?{params}", "PROMETHEUS_BEARER_TOKEN"
        )
        if payload.get("status") != "success":
            raise RuntimeError(str(payload.get("error") or "Prometheus сообщил об ошибке запроса.")[:500])
        data = payload.get("data", {})
        results = data.get("result", []) if isinstance(data, dict) else []
        series = [
            {"metric": item.get("metric", {}), "values": item.get("values", [])[-120:]}
            for item in results[:30]
        ]
        return {"query": query, "rangeMinutes": minutes, "resultType": data.get("resultType"), "series": series}

    def query_loki(self, query: str, range_minutes: int = 15, limit: int = 100) -> dict[str, Any]:
        if not self.loki_url:
            raise RuntimeError("Loki не настроен: задайте LOKI_URL.")
        if not query.strip() or len(query) > 2000:
            raise ValueError("LogQL-запрос должен содержать от 1 до 2000 символов.")
        if not 1 <= limit <= 200:
            raise ValueError("Лимит Loki должен быть от 1 до 200 строк.")
        minutes = self._range_minutes(range_minutes)
        end_ns = time.time_ns()
        params = urllib.parse.urlencode({
            "query": query,
            "start": str(end_ns - minutes * 60 * 1_000_000_000),
            "end": str(end_ns),
            "limit": limit,
            "direction": "backward",
        })
        payload = self._get_json(
            f"{self.loki_url}/loki/api/v1/query_range?{params}", "LOKI_BEARER_TOKEN"
        )
        if payload.get("status") != "success":
            raise RuntimeError(str(payload.get("error") or "Loki сообщил об ошибке запроса.")[:500])
        data = payload.get("data", {})
        results = data.get("result", []) if isinstance(data, dict) else []
        streams = []
        remaining = limit
        for item in results[:50]:
            values = item.get("values", [])[:remaining]
            if values:
                streams.append({
                    "stream": item.get("stream", {}),
                    "values": [[value[0], str(value[1])[:2000]] for value in values if len(value) >= 2],
                })
                remaining -= len(values)
            if remaining <= 0:
                break
        return {"query": query, "rangeMinutes": minutes, "streams": streams}

    def registry(self) -> dict[str, Any]:
        tools: dict[str, Any] = {}
        if self.prometheus_url:
            tools["query_prometheus"] = self.query_prometheus
        if self.loki_url:
            tools["query_loki"] = self.query_loki
        return tools
