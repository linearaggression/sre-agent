from __future__ import annotations

import os
import json
import re
import urllib.error
import urllib.request
from typing import Any, Protocol


class InvestigationModel(Protocol):
    """Provider boundary: select one allowed tool or finish with a report."""

    def select_tool(
        self,
        problem: str,
        observations: list[dict[str, Any]],
        available_tools: list[str],
    ) -> dict[str, Any] | None: ...

    def write_report(self, problem: str, observations: list[dict[str, Any]]) -> dict[str, Any]: ...


def _items(observations: list[dict[str, Any]], tool_name: str) -> list[dict[str, Any]]:
    for observation in reversed(observations):
        if observation["tool"] == tool_name and isinstance(observation.get("result"), dict):
            return observation["result"].get("items", [])
    return []


def _result(observations: list[dict[str, Any]], tool_name: str, namespace: str, name: str | None = None):
    for observation in reversed(observations):
        if observation["tool"] != tool_name:
            continue
        args = observation.get("arguments", {})
        resource_name = args.get("name", args.get("involved_object"))
        if args.get("namespace") == namespace and (name is None or resource_name == name):
            return observation.get("result")
    return None


def _usable_log_text(value: Any) -> str:
    lines = str(value or "").splitlines()
    return "\n".join(
        line for line in lines
        if "unable to retrieve container logs for containerd://" not in line.casefold()
    ).strip()


def _abnormal_pods(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pods = _items(observations, "list_pods")
    result = []
    for pod in pods:
        statuses = pod.get("containerStatuses", []) + pod.get("initContainerStatuses", [])
        reasons = [
            state.get("waiting", {}).get("reason", "")
            for status in statuses
            for state in [status.get("state", {})]
        ]
        repeated_failure = any(
            status.get("restartCount", 0) > 0
            and (status.get("lastTermination") or {}).get("exitCode", 0) != 0
            for status in statuses
        )
        if pod.get("ready") is False or pod.get("phase") in {"Pending", "Failed", "Unknown"} or repeated_failure or any(
            reason in {"CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError"}
            for reason in reasons
        ):
            result.append(pod)
    return result


def _is_crashloop(pod: dict[str, Any]) -> bool:
    statuses = pod.get("containerStatuses", []) + pod.get("initContainerStatuses", [])
    return any(
        status.get("state", {}).get("waiting", {}).get("reason") == "CrashLoopBackOff"
        or (
            status.get("restartCount", 0) > 0
            and (status.get("lastTermination") or {}).get("exitCode", 0) != 0
        )
        for status in statuses
    )


def _relevant_pods(problem: str, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    all_pods = _items(observations, "list_pods")
    prompt = problem.casefold()
    mentioned_names = [
        token for token in re.findall(r"[a-z0-9][a-z0-9.-]*", prompt)
        if "-" in token or any(char.isdigit() for char in token)
    ]
    named = [
        pod for pod in all_pods
        if pod["name"].casefold() in prompt
        or any(pod["name"].casefold().startswith(token + "-") for token in mentioned_names)
    ]
    if named:
        return named
    pods = _abnormal_pods(observations)
    if any(token in prompt for token in ("crashloop", "crash loop")):
        return [pod for pod in pods if _is_crashloop(pod)]
    if any(token in prompt for token in ("imagepull", "image pull", "pull image")):
        return [pod for pod in pods if any(
            status.get("state", {}).get("waiting", {}).get("reason", "") in {"ImagePullBackOff", "ErrImagePull"}
            for status in pod.get("containerStatuses", []) + pod.get("initContainerStatuses", [])
        )]
    return pods


def _scope_observations(problem: str, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """When the user names a target Pod/Deployment, omit unrelated namespace findings from the report prompt."""
    targets = _relevant_pods(problem, observations)
    if not targets:
        return observations
    keys = {(pod.get("namespace"), pod.get("name")) for pod in targets}
    scoped: list[dict[str, Any]] = []
    for observation in observations:
        tool = observation.get("tool")
        result = observation.get("result")
        if not isinstance(result, dict):
            scoped.append(observation)
            continue
        copied = {**observation, "result": dict(result)}
        if tool == "list_pods":
            copied["result"]["items"] = [
                pod for pod in result.get("items", [])
                if (pod.get("namespace"), pod.get("name")) in keys
            ]
        elif tool == "get_pod":
            if (result.get("namespace"), result.get("name")) not in keys:
                continue
        elif tool == "list_events":
            copied["result"]["items"] = [
                event for event in result.get("items", [])
                if any(
                    event.get("namespace") == namespace
                    and event.get("involvedObject") == f"Pod/{name}"
                    for namespace, name in keys
                )
            ]
        elif tool == "get_pod_logs":
            log_pod = str(result.get("pod", ""))
            if not any(log_pod == f"{namespace}/{name}" for namespace, name in keys):
                continue
        elif tool == "list_deployments":
            copied["result"]["items"] = [
                deployment for deployment in result.get("items", [])
                if any(
                    deployment.get("namespace") == namespace
                    and name.startswith(str(deployment.get("name", "")) + "-")
                    for namespace, name in keys
                )
            ]
        scoped.append(copied)
    return scoped


class MockInvestigationModel:
    """Deterministic local model substitute used until a real provider is configured."""

    def select_tool(
        self,
        problem: str,
        observations: list[dict[str, Any]],
        available_tools: list[str],
    ) -> dict[str, Any] | None:
        names = {item["tool"] for item in observations}
        if "list_namespaces" not in names:
            return {"name": "list_namespaces", "arguments": {}}
        if "list_pods" not in names:
            return {"name": "list_pods", "arguments": {}}

        targets = _relevant_pods(problem, observations)
        for pod in targets:
            ns, name = pod["namespace"], pod["name"]
            if _result(observations, "get_pod", ns, name) is None:
                return {"name": "get_pod", "arguments": {"namespace": ns, "name": name}}
            if _result(observations, "list_events", ns, name) is None:
                return {"name": "list_events", "arguments": {"namespace": ns, "involved_object": name}}
            reasons = " ".join(
                status.get("state", {}).get("waiting", {}).get("reason", "")
                for status in pod.get("containerStatuses", []) + pod.get("initContainerStatuses", [])
            )
            if "CrashLoopBackOff" in reasons or _is_crashloop(pod):
                pod_info = _result(observations, "get_pod", ns, name) or {}
                containers = pod_info.get("containers", [])
                if containers:
                    container = containers[0]["name"]
                    if _result(observations, "get_pod_logs", ns, name) is None:
                        return {
                            "name": "get_pod_logs",
                            "arguments": {"namespace": ns, "name": name, "container": container, "previous": True},
                        }
            if _result(observations, "list_deployments", ns) is None:
                return {"name": "list_deployments", "arguments": {"namespace": ns}}

        # If Kubernetes reports no unhealthy pod, inspect recent warning events once.
        if not targets and "list_events" not in names:
            return {"name": "list_events", "arguments": {}}
        return None

    def write_report(self, problem: str, observations: list[dict[str, Any]]) -> dict[str, Any]:
        pods = _relevant_pods(problem, observations)
        items = [
            (obs.get("result") or {}).get("items", [])
            for obs in observations if obs["tool"] == "list_events"
        ]
        events = [event for group in items for event in group]
        log_results = [obs.get("result", {}) for obs in observations if obs["tool"] == "get_pod_logs"]
        resources = [f"Pod {pod['namespace']}/{pod['name']}" for pod in pods]
        evidence: list[str] = []
        hypotheses: list[str] = []
        recommendations: list[str] = []
        prompt = problem.casefold()
        deployments = [
            deployment
            for deployment in _items(observations, "list_deployments")
            if str(deployment.get("name", "")).casefold() in prompt
        ]
        for deployment in deployments:
            resources.append(f"Deployment {deployment['namespace']}/{deployment['name']}")
            evidence.append(
                f"Deployment {deployment['namespace']}/{deployment['name']}: "
                f"desired replicas={deployment.get('replicas', 0)}, "
                f"ready replicas={deployment.get('readyReplicas', 0)}, "
                f"available replicas={deployment.get('availableReplicas', 0)}, "
                f"updated replicas={deployment.get('updatedReplicas', 0)}, "
                f"unavailable replicas={deployment.get('unavailableReplicas', 0)}."
            )

        for pod in pods:
            statuses = pod.get("containerStatuses", []) + pod.get("initContainerStatuses", [])
            reasons = [
                (status.get("state", {}).get("waiting") or {}).get("reason")
                for status in statuses
            ]
            messages = [
                (status.get("state", {}).get("waiting") or {}).get("message")
                for status in statuses
            ]
            restarts = sum(status.get("restartCount", 0) for status in statuses)
            if _is_crashloop(pod):
                waiting_reason = next((
                    status.get("state", {}).get("waiting", {}).get("reason")
                    for status in statuses
                    if status.get("state", {}).get("waiting", {}).get("reason")
                ), None)
                if waiting_reason == "CrashLoopBackOff":
                    evidence.append(f"{pod['namespace']}/{pod['name']} reports CrashLoopBackOff and {restarts} container restart(s).")
                else:
                    last_exit = next((
                        (status.get("lastTermination") or {}).get("exitCode")
                        for status in statuses if status.get("lastTermination")
                    ), "unknown")
                    evidence.append(f"{pod['namespace']}/{pod['name']} has restarted {restarts} time(s); its last terminated container exited with code {last_exit}.")
                pod_logs = [
                    _usable_log_text(result.get("logs", ""))
                    for result in log_results
                    if result.get("pod") == f"{pod['namespace']}/{pod['name']}"
                ]
                log_excerpt = next((log.strip() for log in pod_logs if log.strip()), "")
                if log_excerpt:
                    hypotheses.append("Вероятная причина — процесс контейнера завершается после запуска; логи предыдущего запуска показывают: " + log_excerpt[-500:])
                else:
                    hypotheses.append("Контейнер завершается после запуска; доступные данные не показывают точную причину.")
                recommendations.append("Проверьте команду запуска, конфигурацию и зависимости контейнера; сопоставьте их с логами предыдущего запуска.")
            elif any(reason in {"ImagePullBackOff", "ErrImagePull"} for reason in reasons):
                pod_events = [
                    event for event in events
                    if event.get("namespace") == pod["namespace"]
                    and event.get("involvedObject") == f"Pod/{pod['name']}"
                ]
                event_messages = " ".join(event.get("message", "") for event in pod_events)
                evidence.append(f"{pod['namespace']}/{pod['name']} reports image pull failure: {'; '.join(m for m in messages if m) or ', '.join(r for r in reasons if r)}.")
                if "lookup " in event_messages.casefold() and any(
                    marker in event_messages.casefold() for marker in ("no such host", "server misbehaving")
                ):
                    hypotheses.append("Вероятная причина — Kubernetes не может разрешить DNS-имя registry; это подтверждается сообщением события о DNS lookup.")
                    recommendations.append("Проверьте hostname registry и DNS-разрешение из узлов кластера.")
                elif any(marker in event_messages.casefold() for marker in ("manifest unknown", "not found", "status code 404")):
                    hypotheses.append("Вероятная причина — указанный образ или тег отсутствует в registry; Kubernetes получил ответ not found.")
                    recommendations.append("Проверьте имя образа и тег в Deployment и наличие такого тега в registry.")
                elif any(marker in event_messages.casefold() for marker in ("unauthorized", "authentication required", "denied: requested access")):
                    hypotheses.append("Вероятная причина — registry отклонил запрос из-за отсутствующих или неверных учётных данных.")
                    recommendations.append("Проверьте права доступа и конфигурацию imagePullSecret для namespace.")
                else:
                    hypotheses.append("Kubernetes не смог скачать указанный образ; собранные события не позволяют точно различить неверный образ, недоступный registry и ошибку аутентификации.")
                    recommendations.append("Проверьте имя и тег образа, доступность registry и наличие корректного imagePullSecret.")
            elif pod.get("ready") is False:
                condition = pod.get("readinessCondition") or {}
                pod_events = [
                    event for event in events
                    if event.get("namespace") == pod["namespace"]
                    and event.get("involvedObject") == f"Pod/{pod['name']}"
                ]
                probe_event = next((
                    event for event in reversed(pod_events)
                    if "readiness probe failed" in event.get("message", "").casefold()
                ), None)
                evidence.append(
                    f"{pod['namespace']}/{pod['name']} is in phase {pod.get('phase', 'unknown')} "
                    f"with Ready condition {condition.get('status', 'False')}"
                    + (f" ({condition.get('reason')}: {condition.get('message')})" if condition.get("reason") or condition.get("message") else ".")
                )
                if probe_event:
                    hypotheses.append(
                        "Вероятная причина — Pod не проходит readiness probe; Kubernetes сообщает: "
                        + probe_event.get("message", "Warning Event указывает на отказ readiness probe.")
                    )
                    recommendations.append("Сверьте параметры readiness probe с портом и путём, которые обслуживает контейнер.")
                else:
                    hypotheses.append("Pod не готов принимать трафик; причина не подтверждена полученными данными.")
                    recommendations.append("Проверьте относящиеся к Pod Events и конфигурацию readiness probe.")
            elif pod.get("ready") is True:
                evidence.append(f"{pod['namespace']}/{pod['name']} is Running and Ready.")
            else:
                evidence.append(f"{pod['namespace']}/{pod['name']} is in phase {pod.get('phase', 'unknown')}.")
                if pod.get("phase") in {"Pending", "Failed", "Unknown"}:
                    hypotheses.append("Состояние Pod ненормальное, но собранных данных недостаточно для точного объяснения.")

        for event in events:
            if pods and not any(
                event.get("namespace") == pod.get("namespace")
                and event.get("involvedObject") == f"Pod/{pod.get('name')}"
                for pod in pods
            ):
                continue
            if event.get("type") == "Warning":
                evidence.append(f"Event {event.get('reason', 'Warning')} for {event.get('involvedObject', '')}: {event.get('message', '')}")
        for result in log_results:
            usable_logs = _usable_log_text(result.get("logs", ""))
            if usable_logs:
                evidence.append(f"Логи {result.get('pod', '')}/{result.get('container', '')}: {usable_logs[:1200]}")
            if result.get("error"):
                evidence.append(f"Логи недоступны: {result['error']}")

        tool_errors = [
            f"{obs['tool']}: {obs['result']['error']}"
            for obs in observations
            if isinstance(obs.get("result"), dict) and obs["result"].get("error")
        ]
        if not pods and not tool_errors:
            hypotheses.append("В момент расследования явных проблемных Pod не обнаружено.")
            recommendations.append("Проверьте временной интервал инцидента и повторите расследование, если проблема продолжается.")
            for event in events:
                evidence.append(f"Event {event.get('reason', '')} for {event.get('involvedObject', '')}: {event.get('message', '')}")
        elif not pods:
            hypotheses.append("Причину установить не удалось: Kubernetes API вернул ошибку, а не подтверждение нормального состояния кластера.")
            recommendations.append("Проверьте доступность кластера и права чтения в kubeconfig, затем повторите расследование.")

        limitations = []
        if tool_errors:
            limitations.append("Не все данные удалось получить: " + "; ".join(tool_errors))
        if not any(obs["tool"] == "list_events" for obs in observations):
            limitations.append("События Kubernetes не были получены.")
        if any(_is_crashloop(pod) for pod in pods) and (
            not log_results or any(not item.get("logs") for item in log_results)
        ):
            limitations.append("Логи контейнера не были получены.")
        return {
            "summary": problem.strip(),
            "resources": resources,
            "facts": evidence,
            "hypotheses": hypotheses,
            "recommendations": recommendations,
            "limitations": limitations,
        }


class OllamaInvestigationModel:
    """Local Ollama adapter; the model can call only the supplied read-only tools."""

    REPORT_SCHEMA = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "resources": {"type": "array", "items": {"type": "string"}},
            "facts": {"type": "array", "items": {"type": "string"}},
            "hypotheses": {"type": "array", "items": {"type": "string"}},
            "recommendations": {"type": "array", "items": {"type": "string"}},
            "limitations": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["summary", "resources", "facts", "hypotheses", "recommendations", "limitations"],
        "additionalProperties": False,
    }

    TOOL_SCHEMAS = {
        "list_namespaces": {"type": "object", "properties": {}},
        "list_pods": {"type": "object", "properties": {
            "namespace": {"type": "string", "description": "Optional namespace filter"},
        }},
        "get_pod": {"type": "object", "properties": {
            "namespace": {"type": "string"}, "name": {"type": "string"},
        }, "required": ["namespace", "name"]},
        "list_events": {"type": "object", "properties": {
            "namespace": {"type": "string", "description": "Optional namespace filter"},
            "involved_object": {"type": "string", "description": "Optional Pod name filter"},
        }},
        "list_deployments": {"type": "object", "properties": {
            "namespace": {"type": "string", "description": "Optional namespace filter"},
        }},
        "get_pod_logs": {"type": "object", "properties": {
            "namespace": {"type": "string"}, "name": {"type": "string"},
            "container": {"type": "string"},
            "previous": {"type": "boolean", "description": "Read the previous container instance logs"},
        }, "required": ["namespace", "name", "container"]},
        "query_prometheus": {"type": "object", "properties": {
            "query": {"type": "string", "description": "PromQL query for relevant metrics"},
            "range_minutes": {"type": "integer", "minimum": 1, "maximum": 60},
            "step_seconds": {"type": "integer", "minimum": 5, "maximum": 300},
        }, "required": ["query"]},
        "query_loki": {"type": "object", "properties": {
            "query": {"type": "string", "description": "LogQL query for relevant logs"},
            "range_minutes": {"type": "integer", "minimum": 1, "maximum": 60},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        }, "required": ["query"]},
    }

    def __init__(self) -> None:
        self.base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        self.model = os.getenv("OLLAMA_MODEL", "hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M")
        self.num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
        self.timeout = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "300"))

    def _chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
              json_format: bool | dict[str, Any] = False, num_predict: int = 512) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "5m",
            "options": {"num_ctx": self.num_ctx, "num_predict": num_predict, "temperature": 0.1},
        }
        if tools:
            body["tools"] = tools
        body["think"] = False
        if json_format:
            body["format"] = json_format if isinstance(json_format, dict) else "json"
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Не удалось обратиться к Ollama ({self.base_url}): {exc}") from exc

    @staticmethod
    def _observation_text(observations: list[dict[str, Any]]) -> str:
        encoded = json.dumps(observations, ensure_ascii=False, default=str)
        return encoded[-12000:]

    def select_tool(
        self,
        problem: str,
        observations: list[dict[str, Any]],
        available_tools: list[str],
    ) -> dict[str, Any] | None:
        tool_descriptions = {
            "list_namespaces": "List Kubernetes namespaces.",
            "list_pods": "List Pods, phases, Ready condition, container states, and restart counts.",
            "get_pod": "Read detailed Pod information, Ready condition, image names, and container statuses.",
            "list_events": "Read Kubernetes Events, optionally filtered by namespace and Pod name.",
            "list_deployments": "Read Deployment replica and availability status.",
            "get_pod_logs": "Read a container's logs, optionally from its previous instance.",
            "query_prometheus": "Read Prometheus metrics with a PromQL range query over at most the last 60 minutes. Use labels observed in Kubernetes; limit the range and series.",
            "query_loki": "Read Loki logs with a LogQL range query over at most the last 60 minutes. Filter by relevant Kubernetes labels and keep the result limit small.",
        }
        tools = [
            {"type": "function", "function": {
                "name": name,
                "description": tool_descriptions[name],
                "parameters": self.TOOL_SCHEMAS[name],
            }}
            for name in available_tools if name in self.TOOL_SCHEMAS
        ]
        messages = [
            {"role": "system", "content": (
                "Ты помощник SRE для расследования Kubernetes. Выбирай только необходимые инструменты из списка. "
                "Инструменты доступны только для чтения. За один ответ вызови не больше одного инструмента. "
                "Используй результаты предыдущих запросов, не повторяй уже выполненные запросы с теми же аргументами. "
                "Если описание называет конкретный ресурс, считай его основной целью расследования; другие ресурсы "
                "проверяй только при наличии прямой связи по владельцу или событиям. Общий namespace не доказывает связь. "
                "`get_pod` и `get_pod_logs` требуют точное имя Pod из `list_pods`; имя Deployment нельзя считать именем Pod. "
                "Если точное имя неизвестно, сначала вызови `list_pods` с нужным namespace. "
                "Если расследуется Deployment, сопоставь его счётчики реплик со всеми его Pod и их Ready condition; проверь Events неготовых Pod. "
                "Если данных достаточно для заключения, не вызывай инструмент. Не выдумывай состояние кластера."
            )},
            {"role": "user", "content": (
                f"Проблема инженера:\n{problem}\n\n" +
                "Наблюдения, уже полученные из Kubernetes (пусто, если расследование только началось):\n" +
                self._observation_text(observations)
            )},
        ]
        response = self._chat(messages, tools=tools, num_predict=128)
        calls = (response.get("message") or {}).get("tool_calls") or []
        if not calls:
            deployment_reads = [
                item for item in observations
                if item.get("tool") == "list_deployments"
            ]
            for item in deployment_reads:
                namespace = (item.get("arguments") or {}).get("namespace")
                pods_checked = any(
                    observation.get("tool") == "list_pods"
                    and (
                        (observation.get("arguments") or {}).get("namespace") is None
                        or (observation.get("arguments") or {}).get("namespace") == namespace
                    )
                    for observation in observations
                )
                if not pods_checked:
                    return {
                        "name": "list_pods",
                        "arguments": {"namespace": namespace} if namespace else {},
                    }
            pod_lists = [
                item for item in observations
                if item.get("tool") == "list_pods"
                and isinstance(item.get("result"), dict)
                and not item["result"].get("error")
            ]
            for item in pod_lists:
                for pod in item["result"].get("items", []):
                    if pod.get("ready") is not False:
                        continue
                    namespace = pod.get("namespace")
                    name = pod.get("name")
                    events_checked = any(
                        observation.get("tool") == "list_events"
                        and (observation.get("arguments") or {}).get("namespace") == namespace
                        and (observation.get("arguments") or {}).get("involved_object") == name
                        for observation in observations
                    )
                    if not events_checked:
                        return {
                            "name": "list_events",
                            "arguments": {"namespace": namespace, "involved_object": name},
                        }
            return None
        function = calls[0].get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments") or {}
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        if not isinstance(arguments, dict):
            raise ValueError("Модель вернула аргументы инструмента в неверном формате.")
        if name in {"get_pod", "get_pod_logs"}:
            requested_name = str(arguments.get("name") or "")
            namespace = arguments.get("namespace")
            pod_lists = [
                item for item in observations
                if item.get("tool") == "list_pods"
                and isinstance(item.get("result"), dict)
                and not item["result"].get("error")
            ]
            if not pod_lists:
                return {"name": "list_pods", "arguments": {"namespace": namespace} if namespace else {}}

            pods_by_key = {
                (pod.get("namespace"), pod.get("name")): pod
                for item in pod_lists
                for pod in item["result"].get("items", [])
                if not namespace or pod.get("namespace") == namespace
            }
            pods = list(pods_by_key.values())
            exact = [pod for pod in pods if pod.get("name") == requested_name]
            matches = exact or [
                pod for pod in pods
                if requested_name and str(pod.get("name", "")).startswith(requested_name + "-")
            ]
            if len(matches) == 1:
                arguments["name"] = matches[0]["name"]
                arguments["namespace"] = matches[0]["namespace"]
            elif not any(not (item.get("arguments") or {}).get("namespace") for item in pod_lists):
                # The namespace-scoped list did not contain a unique target; check other namespaces once.
                return {"name": "list_pods", "arguments": {}}
            else:
                # Do not send a guessed or stale Pod name to the Kubernetes API.
                return None
        # End early instead of looping forever if the model repeats an identical read.
        if any(item.get("tool") == name and item.get("arguments") == arguments for item in observations):
            return None
        return {"name": name, "arguments": arguments}

    def write_report(self, problem: str, observations: list[dict[str, Any]]) -> dict[str, Any]:
        observations = _scope_observations(problem, observations)
        messages = [
            {"role": "system", "content": (
                "Составь короткое заключение по расследованию Kubernetes. Используй только переданные наблюдения из Kubernetes, Prometheus и Loki. "
                "Факты должны дословно опираться на результаты инструментов. Не добавляй ресурсы, симптомы или причины, "
                "которых нет в наблюдениях. Гипотезы помечай как предположения и поясняй, какими фактами они поддержаны. "
                "Если описание называет конкретный ресурс, заключение должно относиться к нему и доказанно связанным "
                "ресурсам. Не включай независимые неисправности из того же namespace и не объединяй их причины. "
                "Совпадение namespace само по себе не доказывает связь между ресурсами. "
                "Каждая гипотеза должна опираться на конкретное наблюдение. Не добавляй общие альтернативы про образ, "
                "ресурсы или конфигурацию, если соответствующих симптомов нет в данных. Имя или версия образа сами "
                "по себе не доказывают, что образ вызывает сбой. Не называй сбой программной ошибкой без stack trace "
                "или другого прямого свидетельства. Если точная причина не подтверждена, явно скажи об этом. "
                "Рекомендации должны относиться к выявленным фактам; не предлагай повторить уже выполненные запросы. "
                "Ограничения указывай только реальные пробелы в собранных данных. "
                "summary — одно короткое предложение; в каждом списке не более двух коротких пунктов. "
                "Верни JSON с полями summary (строка), resources, facts, hypotheses, recommendations, limitations "
                "(массивы строк). Отвечай по-русски."
            )},
            {"role": "user", "content": (
                f"Описание проблемы:\n{problem}\n\n" +
                "Результаты read-only запросов к Kubernetes, Prometheus и Loki:\n" + self._observation_text(observations)
            )},
        ]
        response = self._chat(messages, json_format=self.REPORT_SCHEMA, num_predict=512)
        content = (response.get("message") or {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Модель вернула пустое заключение.")
        report = json.loads(content)
        if not isinstance(report, dict):
            raise ValueError("Модель вернула заключение не в виде JSON-объекта.")
        cleaned: dict[str, Any] = {"summary": str(report.get("summary") or problem.strip())}
        for field in ("resources", "facts", "hypotheses", "recommendations", "limitations"):
            value = report.get(field, [])
            cleaned[field] = [str(item) for item in value] if isinstance(value, list) else []
        return cleaned


class CloudRuInvestigationModel(OllamaInvestigationModel):
    def __init__(self) -> None:
        self.base_url = os.getenv(
            "CLOUDRU_BASE_URL", "https://foundation-models.api.cloud.ru/v1"
        ).rstrip("/")
        self.model = os.getenv("CLOUDRU_MODEL", "GigaChat/GigaChat-4-708B-A41")
        self.api_key = os.getenv("CLOUDRU_API_KEY", "").strip()
        self.timeout = int(os.getenv("CLOUDRU_TIMEOUT_SECONDS", "300"))
        self.report_max_tokens = int(os.getenv("CLOUDRU_REPORT_MAX_TOKENS", "2048"))

    def _chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
              json_format: bool | dict[str, Any] = False, num_predict: int = 512) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("Для Cloud.ru задайте переменную окружения CLOUDRU_API_KEY.")

        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "max_completion_tokens": num_predict,
            "temperature": 0.1,
            "chat_template_kwargs": {"reasoning": False},
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False
        if json_format:
            body["max_completion_tokens"] = max(num_predict, self.report_max_tokens)
            body["response_format"] = (
                {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "kubernetes_investigation_report",
                        "strict": True,
                        "schema": json_format,
                    },
                }
                if isinstance(json_format, dict)
                else {"type": "json_object"}
            )

        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()[:1000]
            suffix = f": {detail}" if detail else ""
            raise RuntimeError(f"Cloud.ru API вернул HTTP {exc.code}{suffix}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Не удалось обратиться к Cloud.ru API ({self.base_url}): {exc}") from exc

        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Cloud.ru API вернул ответ без choices[0].message.") from exc
        return {"message": message}


def create_model(backend: str | None = None) -> InvestigationModel:
    """Construct the configured model backend; Ollama is local and is the default."""
    backend = (backend or os.getenv("MODEL_BACKEND", "ollama")).lower()
    if backend == "mock":
        return MockInvestigationModel()
    if backend == "ollama":
        return OllamaInvestigationModel()
    if backend == "cloudru":
        model = CloudRuInvestigationModel()
        if not model.api_key:
            raise RuntimeError("Для Cloud.ru задайте переменную окружения CLOUDRU_API_KEY.")
        return model
    raise ValueError(f"Unsupported MODEL_BACKEND={backend!r}; choose 'ollama', 'cloudru' or 'mock'.")
