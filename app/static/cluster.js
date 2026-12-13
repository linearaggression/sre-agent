const clusterContent = document.querySelector('#cluster-content');
const clusterSummary = document.querySelector('#cluster-summary');
const clusterUpdated = document.querySelector('#cluster-updated');
const refreshClusterButton = document.querySelector('#refresh-cluster');
const showAllButton = document.querySelector('#show-all');
const showProblemsButton = document.querySelector('#show-problems');
const clusterSearchInput = document.querySelector('#cluster-search');
let clusterData = null;
let clusterFilter = 'all';
let clusterQuery = '';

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

function containerStatusText(container) {
  if (container.state?.waiting) return `Ожидает · ${container.state.waiting.reason || 'причина не указана'}`;
  if (container.state?.terminated) return `Завершён · ${container.state.terminated.reason || 'причина не указана'} · код ${container.state.terminated.exitCode}`;
  if (container.state?.running) return container.ready ? 'Работает · готов' : 'Работает · не готов';
  return 'Состояние неизвестно';
}

function deploymentHasProblem(deployment) {
  return deployment.readyReplicas < deployment.replicas || deployment.unavailableReplicas > 0;
}

function namespaceHasProblem(deployments, pods) {
  return pods.some((pod) => podHealth(pod) !== 'healthy') || deployments.some(deploymentHasProblem);
}

function podMatchesDeployment(pod, deployment) {
  const selectorEntries = Object.entries(deployment.selector || {});
  return selectorEntries.length > 0 && selectorEntries.every(([key, value]) => pod.labels?.[key] === value);
}

function normalizedName(value) {
  return String(value || '').toLocaleLowerCase();
}

function problemDeployments(deployments, pods) {
  return deployments.filter((deployment) => deploymentHasProblem(deployment) || pods.some((pod) => podHealth(pod) !== 'healthy' && podMatchesDeployment(pod, deployment)));
}

function updateFilterButtons() {
  const showAll = clusterFilter === 'all';
  showAllButton.classList.toggle('active', showAll);
  showProblemsButton.classList.toggle('active', !showAll);
  showAllButton.setAttribute('aria-pressed', String(showAll));
  showProblemsButton.setAttribute('aria-pressed', String(!showAll));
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
  const sortedNamespaces = [...namespaces].sort((left, right) => {
    const leftDeployments = deployments.filter((item) => item.namespace === left.name);
    const rightDeployments = deployments.filter((item) => item.namespace === right.name);
    const leftPods = pods.filter((item) => item.namespace === left.name);
    const rightPods = pods.filter((item) => item.namespace === right.name);
    const problemOrder = Number(namespaceHasProblem(rightDeployments, rightPods)) - Number(namespaceHasProblem(leftDeployments, leftPods));
    return problemOrder || left.name.localeCompare(right.name);
  }).filter((namespace) => {
    const nsDeployments = deployments.filter((item) => item.namespace === namespace.name);
    const nsPods = pods.filter((item) => item.namespace === namespace.name);
    const relevantDeployments = clusterFilter === 'problems' ? problemDeployments(nsDeployments, nsPods) : nsDeployments;
    const relevantPods = clusterFilter === 'problems'
      ? nsPods.filter((pod) => podHealth(pod) !== 'healthy' || relevantDeployments.some((deployment) => podMatchesDeployment(pod, deployment)))
      : nsPods;
    if (clusterFilter === 'problems' && !namespaceHasProblem(nsDeployments, nsPods)) return false;
    if (!clusterQuery || normalizedName(namespace.name).includes(clusterQuery)) return true;
    return relevantDeployments.some((deployment) => normalizedName(deployment.name).includes(clusterQuery))
      || relevantPods.some((pod) => normalizedName(pod.name).includes(clusterQuery));
  });
  if (!sortedNamespaces.length) {
    const empty = document.createElement('p');
    empty.className = 'cluster-message';
    empty.textContent = clusterQuery
      ? `По запросу «${clusterSearchInput.value.trim()}» ресурсы не найдены.`
      : 'Проблемных пространств имён и ресурсов не обнаружено.';
    clusterContent.replaceChildren(empty);
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const namespace of sortedNamespaces) {
    const nsPods = pods.filter((item) => item.namespace === namespace.name);
    const allNamespaceDeployments = deployments.filter((item) => item.namespace === namespace.name);
    const relevantDeployments = clusterFilter === 'problems' ? problemDeployments(allNamespaceDeployments, nsPods) : allNamespaceDeployments;
    const showWholeNamespace = !clusterQuery || normalizedName(namespace.name).includes(clusterQuery);
    const nsDeployments = showWholeNamespace
      ? relevantDeployments
      : relevantDeployments.filter((deployment) => normalizedName(deployment.name).includes(clusterQuery) || nsPods.some((pod) => normalizedName(pod.name).includes(clusterQuery) && podMatchesDeployment(pod, deployment)));
    const namespacePods = clusterFilter === 'problems'
      ? nsPods.filter((pod) => podHealth(pod) !== 'healthy' || relevantDeployments.some((deployment) => podMatchesDeployment(pod, deployment)))
      : nsPods;
    const shownPods = showWholeNamespace
      ? namespacePods
      : namespacePods.filter((pod) => nsDeployments.some((deployment) => podMatchesDeployment(pod, deployment)) || (normalizedName(pod.name).includes(clusterQuery) && !relevantDeployments.some((deployment) => podMatchesDeployment(pod, deployment))));
    const attachedPods = new Set();
    const details = document.createElement('details');
    details.className = 'namespace-card';
    details.open = namespaceHasProblem(nsDeployments, nsPods);
    const summary = document.createElement('summary');
    const name = document.createElement('strong');
    name.textContent = namespace.name;
    const meta = document.createElement('span');
    meta.textContent = `${nsDeployments.length} Deployment · ${shownPods.length} Pod`;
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
      if (deploymentHasProblem(deployment)) replicas.className = 'resource-status problem-text';
      heading.append(title, replicas);
      card.append(heading);
      appendReplicaBar(card, deployment);
      const selector = deployment.selector || {};
      const selectorEntries = Object.entries(selector);
      const matchingPods = selectorEntries.length
        ? shownPods.filter((pod) => selectorEntries.every(([key, value]) => pod.labels?.[key] === value))
        : [];
      matchingPods.forEach((pod) => attachedPods.add(pod.name));
      appendPods(card, matchingPods);
      body.append(card);
    }

    const standalone = shownPods.filter((pod) => !attachedPods.has(pod.name));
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

function appendReplicaBar(parent, deployment) {
  const available = deployment.availableReplicas || 0;
  const unavailable = deployment.unavailableReplicas || 0;
  const total = Math.max(deployment.replicas || 0, available + unavailable);
  const scale = total || 1;
  const bar = document.createElement('div');
  bar.className = 'replica-bar';
  bar.setAttribute('role', 'img');
  bar.setAttribute('aria-label', `Доступно реплик: ${available}; недоступно: ${unavailable}; требуется: ${deployment.replicas || 0}`);
  const healthy = document.createElement('span');
  healthy.className = 'replica-segment replica-available';
  healthy.style.width = `${Math.min(available / scale, 1) * 100}%`;
  const unhealthy = document.createElement('span');
  unhealthy.className = 'replica-segment replica-unavailable';
  unhealthy.style.width = `${Math.min(unavailable / scale, 1) * 100}%`;
  bar.append(healthy, unhealthy);
  parent.append(bar);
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
    const details = document.createElement('details');
    details.className = 'pod-details';
    const summary = document.createElement('summary');
    const expand = document.createElement('span');
    expand.className = 'pod-expand-marker';
    expand.setAttribute('aria-hidden', 'true');
    expand.textContent = '›';
    const indicator = document.createElement('span');
    indicator.className = 'pod-indicator';
    indicator.setAttribute('aria-hidden', 'true');
    const name = document.createElement('span');
    name.className = 'pod-name';
    name.textContent = pod.name;
    const status = document.createElement('span');
    status.className = 'pod-status';
    status.textContent = podStatusText(pod);
    summary.append(expand, indicator, name, status);
    details.append(summary);
    const extra = document.createElement('div');
    extra.className = 'pod-extra';
    const containers = [
      ...(pod.initContainerStatuses || []).map((container) => ({ ...container, kind: 'Init-контейнер' })),
      ...(pod.containerStatuses || []).map((container) => ({ ...container, kind: 'Контейнер' })),
    ];
    for (const container of containers) {
      const line = document.createElement('div');
      line.className = 'container-line';
      const label = document.createElement('strong');
      label.textContent = `${container.kind} ${container.name}`;
      const state = document.createElement('span');
      state.textContent = containerStatusText(container);
      const restarts = document.createElement('span');
      restarts.textContent = `Перезапуски: ${container.restartCount}`;
      line.append(label, state, restarts);
      if (container.lastTermination) {
        const termination = document.createElement('span');
        termination.className = 'container-last-termination';
        termination.textContent = `Последнее завершение: ${container.lastTermination.reason || 'без причины'} · код ${container.lastTermination.exitCode}`;
        line.append(termination);
      }
      extra.append(line);
    }
    const readinessMessage = pod.readinessCondition?.message;
    if (readinessMessage) {
      const readiness = document.createElement('p');
      readiness.className = 'pod-readiness-message';
      readiness.textContent = readinessMessage;
      extra.append(readiness);
    }
    if (!containers.length && !readinessMessage) {
      const empty = document.createElement('p');
      empty.className = 'cluster-message';
      empty.textContent = 'Сведения о контейнерах недоступны.';
      extra.append(empty);
    }
    details.append(extra);
    row.append(details);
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
    clusterData = data;
    renderCluster(clusterData);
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
showAllButton.addEventListener('click', () => {
  clusterFilter = 'all';
  updateFilterButtons();
  if (clusterData) renderCluster(clusterData);
});
showProblemsButton.addEventListener('click', () => {
  clusterFilter = 'problems';
  updateFilterButtons();
  if (clusterData) renderCluster(clusterData);
});
clusterSearchInput.addEventListener('input', () => {
  clusterQuery = normalizedName(clusterSearchInput.value.trim());
  if (clusterData) renderCluster(clusterData);
});
loadClusterOverview();
