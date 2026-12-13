const clusterContent = document.querySelector('#cluster-content');
const clusterSummary = document.querySelector('#cluster-summary');
const clusterUpdated = document.querySelector('#cluster-updated');
const refreshClusterButton = document.querySelector('#refresh-cluster');

function podHealth(pod) {
  if (pod.phase === 'Failed' || pod.ready === false) return 'problem';
  if (pod.phase === 'Pending' || pod.phase === 'Unknown' || pod.ready === null) return 'warning';
  return pod.phase === 'Running' && pod.ready ? 'healthy' : 'warning';
}

function podStatusText(pod) {
  const statuses = [...(pod.initContainerStatuses || []), ...(pod.containerStatuses || [])];
  const waiting = statuses.find((item) => item.state?.waiting?.reason);
  if (waiting) return waiting.state.waiting.reason;
  const terminated = statuses.find((item) => item.state?.terminated?.reason);
  if (terminated) return `${terminated.state.terminated.reason} · код ${terminated.state.terminated.exitCode}`;
  if (pod.phase === 'Running' && pod.ready) return 'Готов';
  if (pod.phase === 'Running') return 'Не готов';
  return pod.phase || 'Состояние неизвестно';
}

function renderCluster(data) {
  const namespaces = data.namespaces || [];
  const deployments = data.deployments || [];
  const pods = data.pods || [];
  const problemPods = pods.filter((pod) => podHealth(pod) !== 'healthy').length;
  const counts = [
    ['Пространства имён', namespaces.length],
    ['Deployments', deployments.length],
    ['Pods', pods.length],
    ['Проблемные Pods', problemPods],
  ];
  clusterSummary.replaceChildren(...counts.map(([label, count]) => {
    const card = document.createElement('div');
    card.className = 'cluster-count';
    const number = document.createElement('strong');
    number.textContent = count;
    const caption = document.createElement('span');
    caption.textContent = label;
    card.append(number, caption);
    if (label === 'Проблемные Pods' && count) card.classList.add('has-problems');
    return card;
  }));

  if (!namespaces.length) {
    clusterContent.innerHTML = '<p class="cluster-message">В кластере нет доступных пространств имён.</p>';
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const namespace of namespaces) {
    const nsDeployments = deployments.filter((item) => item.namespace === namespace.name);
    const nsPods = pods.filter((item) => item.namespace === namespace.name);
    const attachedPods = new Set();
    const details = document.createElement('details');
    details.className = 'namespace-card';
    details.open = nsPods.some((pod) => podHealth(pod) !== 'healthy') || nsDeployments.some((deployment) => deployment.readyReplicas < deployment.replicas || deployment.unavailableReplicas > 0);
    const summary = document.createElement('summary');
    const name = document.createElement('strong');
    name.textContent = namespace.name;
    const meta = document.createElement('span');
    meta.textContent = `${nsDeployments.length} Deployment · ${nsPods.length} Pod`;
    summary.append(name, meta);
    details.append(summary);
    const body = document.createElement('div');
    body.className = 'namespace-body';

    for (const deployment of nsDeployments) {
      const card = document.createElement('section');
      card.className = 'deployment-card';
      const heading = document.createElement('div');
      heading.className = 'deployment-heading';
      const title = document.createElement('strong');
      title.textContent = deployment.name;
      const replicas = document.createElement('span');
      replicas.textContent = `обновлено ${deployment.updatedReplicas}/${deployment.replicas} · доступно ${deployment.availableReplicas} · недоступно ${deployment.unavailableReplicas}`;
      if (deployment.readyReplicas < deployment.replicas || deployment.unavailableReplicas > 0) replicas.className = 'resource-status problem-text';
      heading.append(title, replicas);
      card.append(heading);
      const selector = deployment.selector || {};
      const selectorEntries = Object.entries(selector);
      const matchingPods = selectorEntries.length
        ? nsPods.filter((pod) => selectorEntries.every(([key, value]) => pod.labels?.[key] === value))
        : [];
      matchingPods.forEach((pod) => attachedPods.add(pod.name));
      appendPods(card, matchingPods);
      body.append(card);
    }

    const standalone = nsPods.filter((pod) => !attachedPods.has(pod.name));
    if (standalone.length) {
      const card = document.createElement('section');
      card.className = 'deployment-card';
      const heading = document.createElement('div');
      heading.className = 'deployment-heading';
      heading.textContent = 'Pods без Deployment';
      card.append(heading);
      appendPods(card, standalone);
      body.append(card);
    }
    if (!nsDeployments.length && !nsPods.length) {
      const empty = document.createElement('p');
      empty.className = 'cluster-message';
      empty.textContent = 'Ресурсов не найдено.';
      body.append(empty);
    }
    details.append(body);
    fragment.append(details);
  }
  clusterContent.replaceChildren(fragment);
}

function appendPods(parent, pods) {
  if (!pods.length) {
    const empty = document.createElement('p');
    empty.className = 'cluster-message';
    empty.textContent = 'Pods не найдены.';
    parent.append(empty);
    return;
  }
  const list = document.createElement('ul');
  list.className = 'pod-list';
  for (const pod of pods) {
    const row = document.createElement('li');
    row.className = `pod-row pod-${podHealth(pod)}`;
    const indicator = document.createElement('span');
    indicator.className = 'pod-indicator';
    indicator.setAttribute('aria-hidden', 'true');
    const name = document.createElement('span');
    name.className = 'pod-name';
    name.textContent = pod.name;
    const status = document.createElement('span');
    status.className = 'pod-status';
    status.textContent = podStatusText(pod);
    row.append(indicator, name, status);
    list.append(row);
  }
  parent.append(list);
}

async function loadClusterOverview() {
  refreshClusterButton.disabled = true;
  refreshClusterButton.textContent = 'Обновляю…';
  clusterUpdated.textContent = 'Запрашиваю Kubernetes API…';
  try {
    const response = await fetch('/api/cluster');
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    renderCluster(data);
    clusterUpdated.textContent = `Обновлено в ${new Date().toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;
  } catch (error) {
    clusterContent.replaceChildren(Object.assign(document.createElement('p'), { className: 'cluster-message error-note', textContent: error.message }));
    clusterUpdated.textContent = 'Не удалось обновить';
  } finally {
    refreshClusterButton.disabled = false;
    refreshClusterButton.textContent = 'Обновить';
  }
}

refreshClusterButton.addEventListener('click', loadClusterOverview);
loadClusterOverview();
