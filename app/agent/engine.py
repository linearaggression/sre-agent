from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from app.agent.model import InvestigationModel, MockInvestigationModel
from app.kubernetes_tools.client import KubernetesTools
from app.observability.tools import ObservabilityTools


class InvestigationEngine:
    def __init__(self, tools: KubernetesTools, model: InvestigationModel, max_steps: int = 12):
        self.tools = tools
        self.observability = ObservabilityTools()
        self.model = model
        self.max_steps = max_steps

    async def investigate(self, problem: str) -> AsyncIterator[dict[str, Any]]:
        observations: list[dict[str, Any]] = []
        registry = {**self.tools.registry(), **self.observability.registry()}
        model_error: str | None = None
        for step in range(1, self.max_steps + 1):
            try:
                call = self.model.select_tool(problem, observations, list(registry))
            except Exception as exc:
                model_error = str(exc)
                observations.append({"tool": "model", "arguments": {}, "result": {"error": model_error}})
                yield {"type": "error", "message": f"Ошибка модели: {exc}"}
                break
            if call is None:
                break
            name = call.get("name")
            arguments = call.get("arguments", {})
            if name not in registry:
                yield {"type": "error", "message": f"Запрещённый или неизвестный инструмент: {name}"}
                return
            yield {"type": "step", "step": step, "tool": name, "arguments": arguments, "status": "running"}
            try:
                result = registry[name](**arguments)
                observations.append({"tool": name, "arguments": arguments, "result": result})
                yield {"type": "observation", "step": step, "tool": name, "result": result}
            except Exception as exc:
                message = str(exc)
                observations.append({"tool": name, "arguments": arguments, "result": {"error": message}})
                yield {"type": "observation", "step": step, "tool": name, "result": {"error": message}}
                # Configuration/connection failures cannot be resolved by another read.
                if name in {"list_namespaces", "list_pods"}:
                    break
        try:
            if model_error:
                raise RuntimeError(model_error)
            report = self.model.write_report(problem, observations)
        except Exception as exc:
            try:
                report = MockInvestigationModel().write_report(problem, observations)
                report.setdefault("limitations", []).append(
                    f"Текстовое заключение модели не получено ({exc}); отчёт сформирован по собранным данным."
                )
            except Exception:
                report = {
                    "summary": problem,
                    "resources": [],
                    "facts": [],
                    "hypotheses": [],
                    "recommendations": [],
                    "limitations": [f"Не удалось сформировать заключение: {exc}"],
                }
        yield {"type": "result", "result": report}


def encode_sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
