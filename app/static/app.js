const form = document.querySelector('#investigation-form');
const runButton = document.querySelector('#run');
const input = document.querySelector('#problem');
const chat = document.querySelector('#chat');
const welcome = document.querySelector('#welcome');
const newChatButton = document.querySelector('#new-chat');
const modelSelect = document.querySelector('#model-select');
let availableModels = { ollama: true, cloudru: false };

function updateModelBadge() {
  document.querySelector('#model-badge').textContent = modelSelect.value === 'cloudru'
    ? 'Облачная модель · Cloud.ru'
    : 'Локальная модель · Ollama';
}

function syncModelOptions() {
  modelSelect.querySelector('option[value="cloudru"]').disabled = !availableModels.cloudru;
  modelSelect.disabled = runButton.disabled;
}

modelSelect.addEventListener('change', () => {
  localStorage.setItem('sre-agent-model', modelSelect.value);
  updateModelBadge();
});

const toolTitles = {
  list_namespaces: 'Проверяю пространства имён',
  list_pods: 'Проверяю состояние Pod',
  get_pod: 'Изучаю проблемный Pod',
  list_events: 'Проверяю события Kubernetes',
  list_deployments: 'Проверяю Deployment',
  get_pod_logs: 'Читаю логи контейнера',
  query_prometheus: 'Проверяю метрики Prometheus',
  query_loki: 'Ищу логи в Loki',
};

function formatDuration(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds} сек`;
  return `${Math.floor(seconds / 60)} мин ${seconds % 60} сек`;
}

function scrollToBottom() {
  window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
}

function addMessage(role, text) {
  const message = document.createElement('article');
  message.className = `message ${role}`;
  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.textContent = role === 'assistant' ? '⌁' : 'Вы';
  const content = document.createElement('div');
  content.className = 'message-content';
  const label = document.createElement('div');
  label.className = 'message-label';
  label.textContent = role === 'assistant' ? 'SRE Agent' : 'Вы';
  const body = document.createElement('div');
  body.className = 'message-body';
  body.textContent = text;
  content.append(label, body);
  message.append(avatar, content);
  chat.append(message);
  return { message, content };
}

function renderList(title, items) {
  const section = document.createElement('section');
  section.className = 'report-block';
  const heading = document.createElement('h3');
  heading.textContent = title;
  section.append(heading);
  if (!items?.length) {
    const p = document.createElement('p');
    p.className = 'empty';
    p.textContent = 'Не обнаружено';
    section.append(p);
  } else {
    const ul = document.createElement('ul');
    for (const item of items) {
      const li = document.createElement('li');
      li.textContent = item;
      ul.append(li);
    }
    section.append(ul);
  }
  return section;
}

function renderReport(report, content) {
  const summary = document.createElement('p');
  summary.className = 'report-summary';
  summary.textContent = report.summary;
  const reportCard = document.createElement('div');
  reportCard.className = 'report-card';
  reportCard.append(
    summary,
    renderList('Затронутые ресурсы', report.resources),
    renderList('Факты и доказательства', report.facts),
    renderList('Предполагаемые причины', report.hypotheses),
    renderList('Рекомендации', report.recommendations),
    renderList('Ограничения', report.limitations),
  );
  content.append(reportCard);
}

function addActivity(content, title) {
  const activity = document.createElement('div');
  activity.className = 'activity';
  const pulse = document.createElement('span');
  pulse.className = 'pulse';
  const label = document.createElement('span');
  label.className = 'activity-label';
  label.textContent = title;
  const timer = document.createElement('time');
  timer.className = 'activity-time';
  const start = Date.now();
  const update = () => { timer.textContent = formatDuration(Date.now() - start); };
  update();
  const interval = window.setInterval(update, 1000);
  activity.append(pulse, label, timer);
  content.append(activity);
  return {
    element: activity,
    stop() {
      window.clearInterval(interval);
      update();
      pulse.classList.remove('pulse');
      activity.classList.add('activity-done');
    },
    setTitle(value) { label.textContent = value; },
  };
}

function addStep(activity, title) {
  const row = document.createElement('div');
  row.className = 'step-row';
  const bullet = document.createElement('span');
  bullet.className = 'step-bullet';
  const label = document.createElement('span');
  label.textContent = title;
  const duration = document.createElement('time');
  duration.className = 'step-duration';
  row.append(bullet, label, duration);
  activity.element.before(row);
  const start = Date.now();
  const update = () => { duration.textContent = formatDuration(Date.now() - start); };
  update();
  const interval = window.setInterval(update, 1000);
  return {
    finish(detail) {
      window.clearInterval(interval);
      update();
      bullet.classList.add('step-complete');
      if (detail) {
        const note = document.createElement('span');
        note.className = 'step-note';
        note.textContent = detail;
        row.append(note);
      }
    },
  };
}

newChatButton.addEventListener('click', () => {
  chat.replaceChildren(welcome);
  welcome.classList.remove('hidden');
  input.value = '';
  input.focus();
});

input.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    if (!runButton.disabled && input.value.trim().length >= 3) form.requestSubmit();
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const problem = input.value.trim();
  if (problem.length < 3 || runButton.disabled) return;
  welcome.classList.add('hidden');
  addMessage('user', problem);
  const { content } = addMessage('assistant', '');
  const activity = addActivity(content, 'Анализирую запрос');
  input.value = '';
  input.disabled = true;
  runButton.disabled = true;
  syncModelOptions();
  scrollToBottom();
  let currentStep = null;

  try {
    const response = await fetch('/api/investigate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ problem, backend: modelSelect.value }),
    });
    if (!response.ok) throw new Error((await response.text()) || `HTTP ${response.status}`);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split('\n\n');
      buffer = chunks.pop();
      for (const chunk of chunks) {
        const line = chunk.split('\n').find((part) => part.startsWith('data: '));
        if (!line) continue;
        const message = JSON.parse(line.slice(6));
        if (message.type === 'step') {
          if (currentStep) currentStep.finish();
          activity.setTitle('Собираю данные');
          currentStep = addStep(activity, toolTitles[message.tool] || 'Изучаю кластер');
          scrollToBottom();
        }
        if (message.type === 'observation') {
          if (currentStep) {
            currentStep.finish(message.result?.error ? 'Не удалось получить данные' : 'Готово');
            currentStep = null;
          }
          activity.setTitle('Анализирую данные');
          scrollToBottom();
        }
        if (message.type === 'error') {
          if (currentStep) { currentStep.finish('Ошибка'); currentStep = null; }
          activity.setTitle('Продолжаю с доступными данными');
        }
        if (message.type === 'result') {
          if (currentStep) { currentStep.finish(); currentStep = null; }
          activity.stop();
          renderReport(message.result, content);
          scrollToBottom();
        }
      }
    }
    if (!activity.element.classList.contains('activity-done')) {
      if (currentStep) currentStep.finish();
      activity.stop();
      const notice = document.createElement('p');
      notice.className = 'error-note';
      notice.textContent = 'Поток расследования завершился без итогового заключения.';
      content.append(notice);
    }
  } catch (error) {
    if (currentStep) currentStep.finish('Ошибка');
    activity.stop();
    const notice = document.createElement('p');
    notice.className = 'error-note';
    notice.textContent = `Не удалось выполнить расследование: ${error.message}`;
    content.append(notice);
    scrollToBottom();
  } finally {
    input.disabled = false;
    runButton.disabled = false;
    syncModelOptions();
    input.focus();
  }
});

fetch('/api/health').then((response) => response.json()).then((data) => {
  availableModels = data.available_models || availableModels;
  const savedModel = localStorage.getItem('sre-agent-model');
  const preferredModel = savedModel || data.model;
  modelSelect.value = availableModels[preferredModel] ? preferredModel : 'ollama';
  syncModelOptions();
  updateModelBadge();
  const sources = data.available_sources || {};
  const configuredSources = ['prometheus', 'loki'].filter((source) => sources[source]);
  const sourceLabel = configuredSources.map((source) => source === 'prometheus' ? 'Prometheus' : 'Loki');
  const clusterLabel = data.kubernetes_mode === 'cluster' ? 'Внутри кластера' : 'Текущий kubeconfig';
  document.querySelector('#cluster-mode').textContent = [clusterLabel, ...sourceLabel].join(' · ');
}).catch(() => {
  document.querySelector('#model-badge').textContent = 'Модель недоступна';
});
