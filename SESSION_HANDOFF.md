# Передача контекста: Kubernetes SRE Agent MVP

Дата обновления: 2026-12-13

## Направление и среда

- Спецификация MVP — в `AGENTS.md`; инструкции запуска — в `README.md`.
- Стек: FastAPI/Python и HTML/CSS/JavaScript. Kind `sre-agent`, namespace `sre-agent-demo`, Windows-хост и текущий kubeconfig.
- Согласованы оба провайдера: локальная Ollama `hf.co/ggml-org/Qwen3.5-4B-GGUF:Q4_K_M` (CPU, около 3.4 GB, медленная генерация) и Cloud.ru Foundation Models/GigaChat. Не запрашивать повторный выбор.
- В последней проверке `kubectl` работал, контекст был `kind-sre-agent`; после переключения `/api/health` показывает Cloud.ru и kubeconfig. В новой сессии проверять локальные API/health заново, не полагаться на состояние процессов.
- Работа ведётся на Windows-хосте: не заходить внутрь контейнера Kind. Пользователь предпочитает самостоятельные действия и короткие инструкции; просить запускать команды только при ограничении доступа среды.

## Реализовано

- `app/agent/model.py`: общий `InvestigationModel`, Mock, Ollama и Cloud.ru adapter. `MODEL_BACKEND=ollama|cloudru|mock` задаёт backend по умолчанию; UI передаёт `backend=ollama|cloudru` на каждый запуск. `/api/health` сообщает доступность Cloud.ru только как boolean по наличию ключа; секрет не возвращается. Cloud.ru использует OpenAI-совместимые tools и JSON Schema через `/chat/completions`. Для GigaChat задаётся `chat_template_kwargs.reasoning=false`; лимит JSON-отчёта по умолчанию 2048 (`CLOUDRU_REPORT_MAX_TOKENS`). Настройки в корневом `.env`: `CLOUDRU_API_KEY`, `CLOUDRU_MODEL` (по умолчанию `GigaChat/GigaChat-4-708B-A41`), `CLOUDRU_BASE_URL`, `CLOUDRU_TIMEOUT_SECONDS`. Uvicorn загружает файл через `--env-file .env`; `python-dotenv` добавлен в requirements. Цикл ограничен 12 шагами; модели получают только разрешённые read-only схемы инструментов.
- `app/kubernetes_tools/client.py`: `list_namespaces`, `list_pods`, `get_pod`, `list_events`, `list_deployments`, `get_pod_logs`. Для `get_pod` и логов нужно точное имя Pod; при Deployment-подобном имени адаптер сначала ищет Pod. Не угадывать имена.
- Для названного Pod фильтр оставляет целевой Pod и связанные ресурсы; совпадение namespace само по себе не доказывает связь. Если модель не сформировала ответ, engine строит fallback из уже собранных данных и сообщает ограничение.
- Kubernetes retrieval error вида `unable to retrieve container logs for containerd://...` отделяется от логов приложения.
- UI — чатовые пузыри, короткие статусы и таймеры шагов; новое расследование очищает диалог, история не сохраняется, Enter отправляет, Shift+Enter добавляет строку. Выбор Ollama/Cloud.ru доступен в шапке и запоминается в браузере; Cloud.ru скрыт для выбора, если не задан `CLOUDRU_API_KEY`. Секрет не передаётся в UI. Файлы UI: `app/static/index.html`, `app/static/app.js`, `app/static/style.css`.
- Индикатор UI показывает выбранного провайдера. С Cloud.ru Kubernetes-инструменты остаются локальными, но prompt и выбранные наблюдения (включая Events/логи) отправляются в API.
- По умолчанию `MODEL_BACKEND=ollama`; `MODEL_BACKEND=mock` включает заглушку. Настройки: `OLLAMA_MODEL`, `OLLAMA_BASE_URL`, `OLLAMA_NUM_CTX` (4096), `OLLAMA_TIMEOUT_SECONDS` (300).

## Проверки и фактические результаты

- Исторические проверки: Qwen3.5-4B распознана Ollama с capability `tools`; Python adapter выбирал `list_pods` и разрешал точное имя Pod. `py_compile` проходил после изменений model/engine/client. Синтетические проверки подтвердили фильтрацию CrashLoop, удаление containerd retrieval error и JSON Schema отчёт без постороннего Pod.
- Историческая UI-проверка CrashLoop сначала смешала два Pod и ушла в fallback из-за незавершённого JSON. После JSON Schema следующий запуск оставил целевой `crash-demo`, факты включали exit code 1 и `simulated startup failure`. Позже prompt ужесточили: не утверждать ошибку кода без признака, не обвинять образ по имени/версии, связывать гипотезы с наблюдениями.
- Live CrashLoop через SSE endpoint (2026-12-13): `list_pods`, `get_pod_logs(previous=true)`, `get_pod_logs(previous=false)`, `list_deployments`, `list_events`. Pod имел `CrashLoopBackOff`, 35 рестартов, exit code 1; лог — `simulated startup failure`. Широкие ответы включали также `imagepull-demo`, но итоговый `resources` содержал только CrashLoop. Русский текст результата испортился в выводе среды, поэтому для оценки использован следующий UI-запуск.
- UI CrashLoop: пользовательский отчёт назвал правильный Pod/container, exit code и лог. Гипотеза об имитированном сбое связана с логом. Дополнительная гипотеза о программной ошибке, основанная на `Error` и отсутствии stack trace, не доказана; текущие инструменты stack trace не собирают. UI показал шаги namespaces → Pod → Events → logs дважды; каждый шаг отображался как `0 сек`.
- UI ImagePullBackOff: шаги namespaces → Pod → Events → анализ (6 мин 3 сек). Pod был в `Pending`/`ImagePullBackOff`; Event указал DNS lookup failure `registry.invalid` (`server misbehaving`) через `192.168.65.254:53`. Это подтверждает сбой разрешения DNS, но не неисправность самого resolver. Гипотеза, что registry не ответил на HTTP HEAD, неверна/не подтверждена: DNS-сбой происходит до HTTP-ответа.
- Cloud.ru: API-ключ допускает выбранную модель, `GET /v1/models` вернул 200. При `chat_template_kwargs.reasoning=false` выбор инструмента сработал; JSON Schema отчёту потребовался лимит 2048 токенов. Adapter smoke прошёл (`list_pods` и структурированный отчёт); smoke через `/api/investigate` также прошёл: `list_pods` вернул два Pod и структурированный результат без SSE-события ошибки. Полные сценарии CrashLoop и ImagePull через Cloud.ru ещё не проверены.
- В UI видны названия шагов, но точные имена инструментов и аргументы этих двух запусков не предоставлены. Не утверждать отсутствие fallback без явной индикации. Данные двух отчётов выглядели целевыми; точную изоляцию наблюдений в UI отдельно не проверяли.
- Искусственные причины: `k8s/incidents/crashloop.yaml` запускает `busybox:1.36` с `echo simulated startup failure; exit 1`; `imagepull.yaml` использует `registry.invalid/sre-agent-demo:does-not-exist`. Имена Pod динамические; в одном запуске это были `crash-demo-85569f4559-ln4zc` и `imagepull-demo-58d94c4645-ltjrk`.

## Следующие шаги

1. Улучшить проверку доказательств/формирование отчёта, чтобы CrashLoop `Error` не превращался в утверждение о программной ошибке без данных, а DNS failure — в вывод, что registry не ответил по HTTP.
2. При следующем UI-запуске сверить точные инструменты и аргументы, особенно что CrashLoop логи запрошены с `previous=true`; не запускать дубликат активного расследования.
3. Не добавлять `command`/`args` к read-only данным заранее; рассматривать только если это нужно для подтверждения причины в отчёте.
4. Проверить CrashLoop и ImagePullBackOff через UI с Cloud.ru; сверить фактические инструменты, аргументы и отчёты. Ключ в чат не запрашивать и не выводить.

## Правила работы и Git

- Не менять Python backend во время активного расследования: `uvicorn --reload` может прервать SSE. Qwen на CPU медленная; сообщать прогресс примерно раз в минуту. Для долгого live-запуска предложить пользователю запрос из UI, чтобы он мог сам подождать.
- Всегда различать факты, гипотезы, fallback и live-run; сначала сверять наблюдения и последовательность инструментов, затем чинить одну установленную причину.
- Последний коммит: `9511f7d` («Добавлен провайдер Cloud.ru»). Текущая доработка выбора модели в UI не закоммичена; локальный `.env` игнорируется Git. Перед новым коммитом спросить разрешение, включать только файлы текущего этапа и проверить staged diff. Коммит-сообщения и комментарии — на русском; перед добавлением или изменением комментариев в коде/документах спрашивать пользователя.
