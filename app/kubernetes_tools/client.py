from __future__ import annotations

import os
from typing import Any


def _container_status(status: Any) -> dict[str, Any]:
    state = {}
    if status.state and status.state.waiting:
        state["waiting"] = {"reason": status.state.waiting.reason, "message": status.state.waiting.message}
    if status.state and status.state.terminated:
        state["terminated"] = {
            "reason": status.state.terminated.reason,
            "message": status.state.terminated.message,
            "exitCode": status.state.terminated.exit_code,
        }
    if status.state and status.state.running:
        state["running"] = {"startedAt": str(status.state.running.started_at or "")}
    last_termination = None
    if status.last_state and status.last_state.terminated:
        last_termination = {
            "reason": status.last_state.terminated.reason,
            "message": status.last_state.terminated.message,
            "exitCode": status.last_state.terminated.exit_code,
            "finishedAt": str(status.last_state.terminated.finished_at or ""),
        }
    return {
        "name": status.name,
        "ready": status.ready,
        "restartCount": status.restart_count,
        "state": state,
        "lastTermination": last_termination,
    }


def _readiness(pod_status: Any) -> dict[str, Any]:
    condition = next(
        (item for item in (pod_status.conditions or []) if item.type == "Ready"),
        None,
    )
    if condition is None:
        return {"ready": None, "readinessCondition": None}
    return {
        "ready": condition.status == "True",
        "readinessCondition": {
            "status": condition.status,
            "reason": condition.reason,
            "message": condition.message,
        },
    }


class KubernetesTools:
    """Small allowlist of Kubernetes reads. No mutation methods are exposed."""

    def __init__(self) -> None:
        self._core = None
        self._apps = None

    def _clients(self):
        if self._core is not None:
            return self._core, self._apps
        from kubernetes import client, config

        mode = os.getenv("KUBERNETES_MODE", "kubeconfig").lower()
        if mode == "cluster":
            config.load_incluster_config()
        elif mode == "kubeconfig":
            config.load_kube_config()
        else:
            raise ValueError("KUBERNETES_MODE must be 'kubeconfig' or 'cluster'.")
        self._core, self._apps = client.CoreV1Api(), client.AppsV1Api()
        return self._core, self._apps

    def list_namespaces(self) -> dict[str, Any]:
        core, _ = self._clients()
        result = core.list_namespace(_request_timeout=10)
        return {"items": [{"name": item.metadata.name, "status": item.status.phase} for item in result.items]}

    def list_pods(self, namespace: str | None = None) -> dict[str, Any]:
        core, _ = self._clients()
        result = core.list_namespaced_pod(namespace, _request_timeout=10) if namespace else core.list_pod_for_all_namespaces(_request_timeout=10)
        items = []
        for pod in result.items:
            status = pod.status
            items.append({
                "namespace": pod.metadata.namespace,
                "name": pod.metadata.name,
                "phase": status.phase,
                **_readiness(status),
                "containerStatuses": [_container_status(s) for s in (status.container_statuses or [])],
                "initContainerStatuses": [_container_status(s) for s in (status.init_container_statuses or [])],
            })
        return {"items": items}

    def get_pod(self, namespace: str, name: str) -> dict[str, Any]:
        core, _ = self._clients()
        pod = core.read_namespaced_pod(name, namespace, _request_timeout=10)
        return {
            "namespace": namespace,
            "name": name,
            "phase": pod.status.phase,
            **_readiness(pod.status),
            "node": pod.spec.node_name,
            "containers": [{"name": c.name, "image": c.image} for c in pod.spec.containers],
            "containerStatuses": [_container_status(s) for s in (pod.status.container_statuses or [])],
            "initContainerStatuses": [_container_status(s) for s in (pod.status.init_container_statuses or [])],
            "labels": pod.metadata.labels or {},
        }

    def list_events(self, namespace: str | None = None, involved_object: str | None = None) -> dict[str, Any]:
        core, _ = self._clients()
        kwargs: dict[str, Any] = {"_request_timeout": 10}
        if involved_object:
            kwargs["field_selector"] = f"involvedObject.name={involved_object}"
        result = core.list_namespaced_event(namespace, **kwargs) if namespace else core.list_event_for_all_namespaces(**kwargs)
        return {"items": [{
            "namespace": event.metadata.namespace,
            "type": event.type,
            "reason": event.reason,
            "message": event.message,
            "count": event.count,
            "involvedObject": f"{event.involved_object.kind}/{event.involved_object.name}",
            "lastTimestamp": str(event.last_timestamp or event.event_time or ""),
        } for event in result.items]}

    def list_deployments(self, namespace: str | None = None) -> dict[str, Any]:
        _, apps = self._clients()
        result = apps.list_namespaced_deployment(namespace, _request_timeout=10) if namespace else apps.list_deployment_for_all_namespaces(_request_timeout=10)
        return {"items": [{
            "namespace": item.metadata.namespace,
            "name": item.metadata.name,
            "replicas": item.spec.replicas,
            "readyReplicas": item.status.ready_replicas or 0,
            "availableReplicas": item.status.available_replicas or 0,
            "updatedReplicas": item.status.updated_replicas or 0,
            "unavailableReplicas": item.status.unavailable_replicas or 0,
        } for item in result.items]}

    def cluster_overview(self) -> dict[str, Any]:
        core, apps = self._clients()
        namespaces = core.list_namespace(_request_timeout=10).items
        pods = core.list_pod_for_all_namespaces(_request_timeout=10).items
        deployments = apps.list_deployment_for_all_namespaces(_request_timeout=10).items
        return {
            "namespaces": [{"name": item.metadata.name, "status": item.status.phase} for item in namespaces],
            "pods": [{
                "namespace": item.metadata.namespace,
                "name": item.metadata.name,
                "phase": item.status.phase,
                **_readiness(item.status),
                "labels": item.metadata.labels or {},
                "containerStatuses": [_container_status(status) for status in (item.status.container_statuses or [])],
                "initContainerStatuses": [_container_status(status) for status in (item.status.init_container_statuses or [])],
            } for item in pods],
            "deployments": [{
                "namespace": item.metadata.namespace,
                "name": item.metadata.name,
                "replicas": item.spec.replicas or 0,
                "readyReplicas": item.status.ready_replicas or 0,
                "availableReplicas": item.status.available_replicas or 0,
                "updatedReplicas": item.status.updated_replicas or 0,
                "unavailableReplicas": item.status.unavailable_replicas or 0,
                "selector": item.spec.selector.match_labels or {},
            } for item in deployments],
        }

    def get_pod_logs(self, namespace: str, name: str, container: str, previous: bool = False) -> dict[str, Any]:
        core, _ = self._clients()
        logs = core.read_namespaced_pod_log(
            name, namespace, container=container, previous=previous, tail_lines=200, timestamps=True,
            _request_timeout=10,
        )
        lines = str(logs or "").splitlines()
        retrieval_errors = [
            line for line in lines
            if "unable to retrieve container logs for containerd://" in line.casefold()
        ]
        application_logs = [
            line for line in lines
            if "unable to retrieve container logs for containerd://" not in line.casefold()
        ]
        result = {
            "pod": f"{namespace}/{name}", "container": container, "previous": previous,
            "logs": "\n".join(application_logs)[-12000:],
        }
        if retrieval_errors:
            result["error"] = "Kubernetes/containerd не смог получить часть логов: " + "; ".join(retrieval_errors)
        return result

    def registry(self) -> dict[str, Any]:
        return {
            "list_namespaces": self.list_namespaces,
            "list_pods": self.list_pods,
            "get_pod": self.get_pod,
            "list_events": self.list_events,
            "list_deployments": self.list_deployments,
            "get_pod_logs": self.get_pod_logs,
        }
