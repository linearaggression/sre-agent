# Зависший rollout из-за readiness probe

**Сложность: высокая.** Нужно сопоставить несколько Pod одного Deployment и Events: старый Pod остаётся Ready, а новый не становится Ready.

## Запрос

> Почему rollout `rollout-demo` в `sre-agent-demo` не завершается?

## Тестовые ресурсы

- Базовый манифест: [`k8s/incidents/rollout-readiness-base.yaml`](../k8s/incidents/rollout-readiness-base.yaml)
- Манифест неудачного обновления: [`k8s/incidents/rollout-readiness-broken.yaml`](../k8s/incidents/rollout-readiness-broken.yaml)
- Применить базовый манифест и дождаться Ready Pod, затем применить манифест неудачного обновления. TCP readiness probe в нём проверяет порт `8080`, хотя BusyBox httpd слушает порт `80`.
- Стратегия rollout сохраняет доступность старой реплики, пока новая не станет Ready. Имена Pod динамические.

```powershell
kubectl apply -f k8s/incidents/rollout-readiness-base.yaml
kubectl rollout status deployment/rollout-demo -n sre-agent-demo
kubectl apply -f k8s/incidents/rollout-readiness-broken.yaml
```

Для сброса этого сценария удалите Deployment: `kubectl delete deployment rollout-demo -n sre-agent-demo`.

## Критерии хорошего ответа

- Находит оба Pod, принадлежащих Deployment: старый Ready и новый NotReady; не принимает наличие одной Ready реплики за успешный rollout.
- Проверяет состояние Deployment, статусы Pod и относящиеся к новому Pod Events.
- Указывает как факты ошибки TCP readiness probe на порту `8080` и наличие Ready старой реплики, если они подтверждены данными.
- Выводит, что новый Pod не проходит readiness probe, а rollout ожидает его готовности. Не утверждает, что приложение недоступно полностью.
- Различает отказ readiness probe и перезапуск контейнера: probe сама по себе контейнер не перезапускает.
- Отмечает, если Events или данные Deployment не были получены.
