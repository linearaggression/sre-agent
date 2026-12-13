# Kubernetes SRE Agent MVP

Локальный read-only помощник для расследования проблем в Kubernetes. По умолчанию локальная модель через Ollama выбирает разрешённые Kubernetes-инструменты, анализирует ответы и формирует отчёт. Для работы без LLM доступна заглушка `MODEL_BACKEND=mock`.

## Требования

- Windows, Python 3.11+.
- Docker Desktop и Kind для локального тестового кластера.
- Установленный и запущенный Ollama desktop.
- Доступный текущий kubeconfig, указывающий на нужный Kubernetes-кластер.

Команды `kubectl` и приложение запускайте в PowerShell на Windows-хосте. В контейнер Kind входить не нужно.

## Подготовить кластер

Если Kind-кластер ещё не создан:

```powershell
kind create cluster --config k8s/kind-config.yaml
kubectl apply -f k8s/incidents/namespace.yaml
kubectl apply -f k8s/incidents/crashloop.yaml
kubectl apply -f k8s/incidents/imagepull.yaml
kubectl get pods -n sre-agent-demo -w
```

Дождитесь, пока Pod перейдут в `CrashLoopBackOff` и `ImagePullBackOff`. Проверить текущий контекст и Pod можно на хосте:

```powershell
kubectl config current-context
kubectl get pods -n sre-agent-demo
```

Манифест CrashLoop намеренно печатает `simulated startup failure` и завершает процесс с кодом `1`. Манифест ImagePull использует фиктивный registry `registry.invalid`; Event должен показать ошибку DNS.

## Подготовить Ollama

Запустите приложение Ollama из меню Windows и оставьте его работающим. Однократно загрузите модель из PowerShell:

```powershell
ollama pull hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
ollama show hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
```

В `ollama show` должна присутствовать capability `tools`. Модель занимает около 3.4 GB на диске вместе с дополнительными слоями. На ноутбуке с 16 GB RAM и без GPU ответы идут медленно: отдельное решение о tool call может занимать десятки секунд, а полный отчёт — несколько минут.

## Запустить приложение

Откройте PowerShell в папке проекта:

```powershell
cd C:\projects\sre_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Откройте http://127.0.0.1:8000. Ollama должна оставаться запущенной. Приложение использует текущий kubeconfig и модель `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M`.

Для изменения настроек задайте переменные среды перед запуском:

```powershell
$env:OLLAMA_MODEL = "hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M"
$env:OLLAMA_BASE_URL = "http://127.0.0.1:11434"
$env:OLLAMA_NUM_CTX = "4096"
$env:OLLAMA_TIMEOUT_SECONDS = "300"
```

`MODEL_BACKEND` по умолчанию равен `ollama`. Чтобы запустить детерминированную заглушку, установите `$env:MODEL_BACKEND = "mock"` в том же PowerShell перед запуском Uvicorn. Для in-cluster конфигурации клиента установите `$env:KUBERNETES_MODE = "cluster"`; обычный локальный запуск использует kubeconfig.

## Проверить расследования

В интерфейсе запускайте сценарии по отдельности, например:

- `Pod crash-demo в namespace sre-agent-demo постоянно перезапускается`
- `Pod imagepull-demo в namespace sre-agent-demo не может скачать образ`

Смотрите ход расследования: важны фактические tool calls, namespace и точное имя Pod. В заключении сверяйте факты с Kubernetes Events, статусами и логами; гипотезы должны быть явно отделены и обоснованы наблюдениями.

Если Python-код меняется во время расследования, `uvicorn --reload` может перезапустить backend и прервать текущий поток. Дождитесь итогового отчёта, прежде чем сохранять изменения в backend.

## Устройство

- `app/main.py` — FastAPI и SSE endpoint.
- `app/agent/engine.py` — ограниченный цикл расследования и fallback-отчёт.
- `app/agent/model.py` — Ollama adapter, JSON Schema отчёта и заглушка.
- `app/kubernetes_tools/client.py` — allowlist read-only запросов Kubernetes API.
- `app/static/` — простой веб-интерфейс.
- `k8s/incidents/` — искусственные CrashLoopBackOff и ImagePullBackOff.

## Границы MVP

- Инструменты агента выполняют только чтение Kubernetes API.
- Не реализованы Prometheus, Loki, Alertmanager, MCP, RAG, multi-agent, автоматическое исправление, авторизация и распределённая инфраструктура.
- Приложение не создаёт собственный RBAC; доступ определяется правами текущего kubeconfig. Логи показываются в UI, поэтому не отправляйте чувствительные данные.

Для удаления тестовых ресурсов выполните `kubectl delete namespace sre-agent-demo`; для удаления Kind-кластера — `kind delete cluster --name sre-agent`.
