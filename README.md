# Kubernetes SRE Agent MVP

Read-only помощник для расследования Kubernetes-инцидентов. В интерфейсе можно выбрать локальную Ollama или Cloud.ru GigaChat; выбор запоминается в браузере. API-ключ Cloud.ru хранится только на сервере в `.env`. Обе модели выбирают разрешённые инструменты и формируют отчёт. `MODEL_BACKEND=mock` включает заглушку. Интерфейс — чат с пузырями, статусами и временем шагов. Enter отправляет сообщение, Shift+Enter создаёт новую строку; история не сохраняется.

## Требования

Windows, Python 3.11+, Docker Desktop, Kind и kubeconfig нужного кластера. Для локального режима нужен Ollama Desktop и модель `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M`; для Cloud.ru — API-ключ с разрешением на выбранную модель. Команды запускайте в PowerShell на Windows-хосте, не в контейнере Kind.

## Кластер

Если Kind-кластер ещё не создан:

```powershell
kind create cluster --config k8s/kind-config.yaml
kubectl apply -f k8s/incidents/namespace.yaml
kubectl apply -f k8s/incidents/crashloop.yaml
kubectl apply -f k8s/incidents/imagepull.yaml
kubectl get pods -n sre-agent-demo -w
```

Проверка контекста и Pod:

```powershell
kubectl config current-context
kubectl get pods -n sre-agent-demo
```

Ручные QA-кейсы, промпты, уровни сложности и порядок применения fixtures: [`cases/README.md`](cases/README.md). Манифесты кластера: `k8s/incidents/`.

## Модель и приложение

Для локального режима запустите Ollama Desktop и однократно загрузите модель (около 3.4 GB; на CPU генерация медленная):

```powershell
ollama pull hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
ollama show hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
```

В `ollama show` должна быть capability `tools`. Установите зависимости в PowerShell:

```powershell
cd C:\projects\sre_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Файл `.env` в корне проекта исключён из Git. Без него используются текущий kubeconfig, Ollama и `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M`; `MODEL_BACKEND` задаёт провайдера по умолчанию. Ollama/Cloud.ru можно переключать в интерфейсе без перезапуска.

Параметры локальной Ollama (все значения, кроме `MODEL_BACKEND`, имеют значения по умолчанию):

```dotenv
MODEL_BACKEND=ollama
OLLAMA_MODEL=hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_NUM_CTX=4096
OLLAMA_TIMEOUT_SECONDS=300
```

Для Cloud.ru задайте ключ и модель; добавьте `MODEL_BACKEND=cloudru`, если хотите использовать этот провайдер по умолчанию:

```dotenv
MODEL_BACKEND=cloudru
CLOUDRU_API_KEY=<ваш API-ключ>
CLOUDRU_MODEL=GigaChat/GigaChat-4-708B-A41
CLOUDRU_BASE_URL=https://foundation-models.api.cloud.ru/v1
CLOUDRU_TIMEOUT_SECONDS=300
CLOUDRU_REPORT_MAX_TOKENS=2048
```

## Prometheus и Loki

Интеграции необязательны. Если сервисы доступны приложению, задайте их URL в `.env`; сами запросы выполняются локально, только через read-only HTTP API. Если переменная источника не задана, его инструменты не передаются модели. Для защищённых endpoint можно задать bearer-токены; токены не возвращаются health API.

```dotenv
PROMETHEUS_URL=http://127.0.0.1:9090
PROMETHEUS_BEARER_TOKEN=
LOKI_URL=http://127.0.0.1:3100
LOKI_BEARER_TOKEN=
OBSERVABILITY_TIMEOUT_SECONDS=10
```

Prometheus использует range query PromQL, Loki — range query LogQL. Запросы ограничены интервалом до 60 минут; результаты и таймаут ограничены, изменения и запись в источники не выполняются. Облачная модель получает выбранные наблюдения из этих источников так же, как получает данные Kubernetes.

После настройки запустите приложение из корня проекта через `python -m uvicorn app.main:app --reload --env-file .env` и откройте http://127.0.0.1:8000. Не отправляйте ключ в чат. Cloud.ru получает запросы модели и выбранные наблюдения из настроенных источников; read-only инструменты выполняются локально. Заглушка включается через `MODEL_BACKEND=mock`; для in-cluster режима задайте `KUBERNETES_MODE=cluster`.

## Проверка и устройство

Запускайте кейсы из `cases/` по одному и сравнивайте результат с критериями в том же файле. Автоматического eval-пайплайна пока нет.

Сверяйте реальные вызовы инструментов, namespace и точное имя Pod. Проверяйте, что вывод отделяет факты от гипотез и опирается на Events, статусы и логи. Не считайте отсутствие ошибки в отчёте доказательством того, что fallback не использовался.

Если менять Python во время расследования, `uvicorn --reload` может прервать SSE. Сначала дождитесь итогового отчёта.

- `app/main.py` — FastAPI и SSE; `app/agent/engine.py` — цикл расследования и fallback.
- `app/agent/model.py` — адаптеры моделей и схемы инструментов; `app/kubernetes_tools/client.py` и `app/observability/tools.py` — read-only запросы к источникам.
- `app/static/` — интерфейс; `cases/` — ручные QA-кейсы; `k8s/incidents/` — тестовые Kubernetes-манифесты.

Prometheus и Loki поддерживаются как необязательные read-only источники. Alertmanager, MCP, RAG, multi-agent, автоматические исправления, сложная авторизация и распределённая инфраструктура не входят в MVP. Доступ Kubernetes определяется правами kubeconfig; логи и выбранные наблюдения отображаются или передаются модели, поэтому не подключайте источники с данными, которые нельзя показывать в UI или отправлять выбранному провайдеру модели.

Удалить тестовые ресурсы: `kubectl delete namespace sre-agent-demo`. Удалить Kind-кластер: `kind delete cluster --name sre-agent`.
