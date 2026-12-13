# Kubernetes SRE Agent MVP

Read-only помощник для расследования Kubernetes-инцидентов. В интерфейсе можно выбрать локальную Ollama или Cloud.ru GigaChat; выбор запоминается в браузере. API-ключ Cloud.ru хранится только на сервере в `.env`. Обе модели выбирают разрешённые инструменты и формируют отчёт. `MODEL_BACKEND=mock` включает заглушку. Интерфейс — чат с пузырями, статусами и временем шагов. Enter отправляет сообщение, Shift+Enter создаёт новую строку; история не сохраняется.

## Требования

Windows, Python 3.11+, Docker Desktop, Kind и kubeconfig нужного кластера. Для локального режима нужен Ollama Desktop и модель `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M`; для Cloud.ru — API-ключ с разрешением на выбранную модель. Команды запускайте в PowerShell на Windows-хосте, не в контейнере Kind.

Модель занимает около 3.4 GB. На CPU генерация медленная: выбор инструмента занимает десятки секунд, а полный отчёт — несколько минут.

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

CrashLoop-манифест печатает `simulated startup failure` и завершает процесс с кодом `1`. ImagePull-манифест использует `registry.invalid`; Event должен показать DNS-ошибку.

## Модель и приложение

Для локального режима запустите Ollama Desktop и однократно загрузите модель:

```powershell
ollama pull hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
ollama show hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
```

В `ollama show` должна быть capability `tools`. Запустите приложение:

```powershell
cd C:\projects\sre_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Создайте настройки в корневом файле `.env` (`C:\projects\sre_agent\.env`). Он исключён из Git. Откройте http://127.0.0.1:8000. По умолчанию без `.env` используются текущий kubeconfig, Ollama и `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M`. `MODEL_BACKEND` задаёт провайдера по умолчанию; переключать Ollama и Cloud.ru можно в интерфейсе без перезапуска.

Для локальной Ollama добавьте в `.env` (строка `MODEL_BACKEND` необязательна, если хотите использовать Ollama по умолчанию):

```dotenv
MODEL_BACKEND=ollama
OLLAMA_MODEL=hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_NUM_CTX=4096
OLLAMA_TIMEOUT_SECONDS=300
```

Для Cloud.ru укажите в `.env` ключ и модель; задайте `MODEL_BACKEND=cloudru`, если хотите выбрать Cloud.ru по умолчанию:

```dotenv
MODEL_BACKEND=cloudru
CLOUDRU_API_KEY=<ваш API-ключ>
CLOUDRU_MODEL=GigaChat/GigaChat-4-708B-A41
CLOUDRU_BASE_URL=https://foundation-models.api.cloud.ru/v1
CLOUDRU_TIMEOUT_SECONDS=300
CLOUDRU_REPORT_MAX_TOKENS=2048
```

После настройки запустите приложение через `python -m uvicorn app.main:app --reload --env-file .env`. Не отправляйте API-ключ в чат и не добавляйте `.env` в Git. Cloud.ru получает запросы модели и переданные ей наблюдения Kubernetes; сами read-only инструменты выполняются локально. Заглушка включается через `MODEL_BACKEND=mock`. Для in-cluster Kubernetes задайте `KUBERNETES_MODE=cluster`.

## Проверка и устройство

Запускайте расследования по одному:

- `Почему перезапускается crash-demo в sre-agent-demo?`
- `Почему Pod imagepull-demo не может запустить контейнер?`

Сверяйте реальные вызовы инструментов, namespace и точное имя Pod. Проверяйте, что вывод отделяет факты от гипотез и опирается на Events, статусы и логи. Не считайте отсутствие ошибки в отчёте доказательством того, что fallback не использовался.

Если менять Python во время расследования, `uvicorn --reload` может прервать SSE. Сначала дождитесь итогового отчёта.

- `app/main.py` — FastAPI и SSE; `app/agent/engine.py` — цикл расследования и fallback.
- `app/agent/model.py` — адаптеры Ollama, Cloud.ru и заглушка; `app/kubernetes_tools/client.py` — allowlist read-only запросов.
- `app/static/` — интерфейс; `k8s/incidents/` — искусственные сценарии.

В MVP нет Prometheus, Loki, Alertmanager, MCP, RAG, multi-agent, автоматических исправлений, авторизации и распределённой инфраструктуры. Доступ определяется правами kubeconfig; логи отображаются в UI, поэтому не отправляйте чувствительные данные.

Удалить тестовые ресурсы: `kubectl delete namespace sre-agent-demo`. Удалить Kind-кластер: `kind delete cluster --name sre-agent`.
