const byId = id => document.getElementById(id);
const selected = new Set();
let mode = 'live';
let busy = false;
let automatic = false;
let version = 0;

function element(tag, content, style = '') {
  const item = document.createElement(tag);
  item.className = style;
  item.textContent = content;
  return item;
}

async function api(path, body) {
  const options = {cache: 'no-store'};
  if (body) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/json', 'X-CSRF-Token': document.querySelector('[name=csrf]').value};
    options.body = JSON.stringify(body);
  }
  const response = await fetch('/api/' + path, options);
  if (response.status === 401) location.assign('/login');
  if (!response.ok) throw Error((await response.json()).detail || 'Request failed');
  return response.json();
}

function renderNode(node) {
  const row = document.createElement('tr');
  const identity = element('td', '');
  const label = element('label', node.display_name || node.id);
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.value = node.id;
  box.disabled = !node.online;
  box.checked = selected.has(node.id);
  box.onchange = () => box.checked ? selected.add(node.id) : selected.delete(node.id);
  label.prepend(box);
  identity.append(label, element('small', [node.display_name ? node.id : null, node.os_user ? 'User ' + node.os_user : null, node.ip, node.mac_address, node.os].filter(Boolean).join(' · ')));
  const status = element('td', node.status, node.status === 'HEALTHY' ? 'good' : 'warn');
  if (node.status === 'CRITICAL') status.className = 'critical';
  if (node.uptime != null) status.append(element('small', Math.floor(node.uptime/60) + ' min up'));
  if (node.ram_next_minute != null) status.append(element('small','RAM in 1 min ~' + node.ram_next_minute + '%'));
  row.append(identity, status);
  for (const metric of ['cpu','memory','disk']) row.append(element('td', node[metric] + '%'));
  row.append(element('td',node.failure_risk == null ? '—' : Math.round(node.failure_risk*100) + '/100'));
  const config = element('td', node.configHash?.slice(0,15) || 'Awaiting agent');
  config.title = node.configHash || '';
  if (node.drift) config.append(element('small', node.diff?.join(', ') || 'Baseline mismatch'));
  else if (node.profile) config.append(element('small', node.profile));
  if (node.disk_kbps != null || node.network_kbps != null) {
    config.append(element('small', 'Disk ' + (node.disk_kbps ?? '—') + ' · Net ' + (node.network_kbps ?? '—') + ' KiB/s'));
  }
  row.append(config);
  return row;
}

function agents(data) {
  automatic = data.automatic;
  byId('repair').textContent = 'Auto-repair · ' + (automatic ? 'On' : 'Off');
  byId('agent-list').replaceChildren(...data.agents.map(agent => {
    const line = element('div','','row entry');
    const name = element('div',agent.id + ' · ' + agent.name);
    name.append(element('small',agent.status + ' · ' + (agent.last_run || 'Waiting for report')));
    const button = element('button',agent.status === 'PAUSED' ? 'Resume' : 'Pause','secondary');
    button.onclick = () => mutate('agents/' + agent.id + '/toggle');
    line.append(name,button);
    return line;
  }));
  byId('jobs').replaceChildren(...data.jobs.map(job => {
    const line = element('div', [job.node_id,job.package,job.status].join(' · '),'row entry');
    if (job.status === 'verified' && job.previous && job.previous !== job.package) {
      const undo = element('button','Restore previous','secondary');
      undo.onclick = () => mutate('config/push',{node_ids:[job.node_id], package_name:job.previous});
      line.append(undo);
    }
    return line;
  }));
  if (!data.jobs.length) byId('jobs').textContent = 'No live deployments yet.';
}

function scores(data) {
  if (!data) return;
  const cards = [
    ['First-pass deployment',data.verified,data.deployments,97],
    ['Anomaly classification',data.correct,data.samples,95],
    ['Rollback recovery',data.recovered,data.injected,93]
  ];
  byId('scores').replaceChildren(...cards.map(([name,count,total,target]) => {
    const card = element('div',name);
    card.append(element('b',total ? (100*count/total).toFixed(1)+'%' : '—'),
      element('small',count+' / '+total+' · Target '+target+'%'));
    return card;
  }));
  byId('scores').append(element('p',data.false_positive+' false positives · '+data.missed+' missed anomalies'));
}

async function loadOperations() {
  const current = ++version;
  if (mode === 'live') refreshNetwork();
  try {
    const [fleet, controls, log] = await Promise.all([
      mode === 'evaluation' ? api('evaluation') : api('nodes?mode='+mode),
      mode === 'live' ? api('agents') : null, api('logs')
    ]);
    if (current !== version) return;
    if (mode === 'evaluation') scores(fleet);
    else {
      byId('node-list').replaceChildren(...fleet.nodes.map(renderNode));
      byId('count').textContent = fleet.nodes.length + ' nodes';
    }
    if (controls) agents(controls);
    byId('logs').replaceChildren(...log.logs.map(item => {
      const row = element('div',item.message,'entry');
      row.prepend(element('small',item.ts + ' · ' + item.source + ' · ' + item.level));
      return row;
    }));
    if (byId('feedback').dataset.connection) byId('feedback').textContent = '';
  } catch (error) {
    byId('feedback').dataset.connection = 'lost';
    byId('feedback').textContent = error.message;
  }
}

async function mutate(path, payload = {}) {
  if (busy) return;
  busy = true;
  byId('feedback').textContent = '';
  delete byId('feedback').dataset.connection;
  try {
    const data = await api(path,payload);
    if (data.results) byId('results').textContent = data.results.map(item => item.node_id + ' · ' + item.status).join(' / ');
    await loadOperations();
  } catch (error) {
    byId('feedback').textContent = error.message;
  } finally {
    busy = false;
  }
}

function switchMode(next) {
  if (busy) return;
  mode = next;
  if (next === 'software') history.replaceState(null,'','#software');
  else if (location.hash === '#software') history.replaceState(null,'',location.pathname);
  selected.clear();
  byId('results').textContent = '';
  byId('node-list').replaceChildren();
  for (const button of document.querySelectorAll('[data-mode]')) button.setAttribute('aria-pressed',button.dataset.mode === mode);
  for (const id of ['network','agents','live','files','users']) if (byId(id)) byId(id).hidden = mode !== 'live';
  byId('evaluation').hidden = mode !== 'evaluation';
  byId('fleet').hidden = mode === 'evaluation' || mode === 'software';
  byId('software').hidden = mode !== 'software';
  if (mode === 'software') loadSoftware();
  byId('reset-demo').hidden = mode !== 'demo';
  byId('fault').hidden = mode !== 'demo';
  byId('fleet-title').textContent = mode === 'demo' ? 'Simulated lab' : 'Live fleet';
  byId('scope').textContent = mode === 'demo' ? 'Simulated changes only. Fail a health check to test rollback.' :
    'Profiles change SmartLab data collection only. Low overhead disables disk I/O and temperature reporting. Auto-repair restores each approved profile.';
  loadOperations();
}
for (const button of document.querySelectorAll('[data-mode]')) button.onclick = () => switchMode(button.dataset.mode);
byId('select').onclick = () => {
  const boxes = [...document.querySelectorAll('#node-list input:enabled')];
  const select = boxes.some(box => !box.checked);
  for (const box of boxes) {
    box.checked = select;
    box.onchange();
  }
};
byId('deploy').onclick = () => {
  if (!selected.size) {
    byId('feedback').textContent = 'Select at least one online node.';
    return;
  }
  mutate('config/push',{mode,node_ids:[...selected],package_name:byId('package').value,
    fail_check:mode === 'demo' && byId('fault').querySelector('input').checked});
};
byId('reset-demo').onclick = () => {
  selected.clear();
  byId('results').textContent = '';
  byId('fault').querySelector('input').checked = false;
  mutate('demo/reset');
};
byId('repair').onclick = () => mutate('config/automatic?enabled=' + !automatic);
byId('run').onclick = () => mutate('evaluation');
for (const link of document.querySelectorAll('aside a')) link.addEventListener('click',() => switchMode('live'));
window.addEventListener('DOMContentLoaded', () => switchMode(location.hash === '#software' ? 'software' : 'live'));
setInterval(() => { if (!busy && mode === 'live') loadOperations(); },5000);


async function refreshNetwork() {
  try {
    const data = await api('network');
    byId('network-time').textContent = data.updated ? 'Updated ' + new Date(data.updated).toLocaleTimeString() : '';
    byId('network-message').textContent = data.error || (data.links.length ? '' : 'No active Wi-Fi or Ethernet connection.');
    byId('network-links').replaceChildren(...data.links.map(link => {
      const section = element('div', '', 'entry');
      const clients = link.peers.filter(peer => !peer.gateway).length;
      const title = link.name === link.kind ? link.kind : link.kind + ' \u00b7 ' + link.name;
      section.append(element('strong', title + ' \u00b7 ' + clients + (clients === 1 ? ' device' : ' devices')));
      section.append(element('small', 'This PC \u00b7 ' + (link.host.join(', ') || link.addresses.join(', '))));
      for (const peer of link.peers) {
        const row = element('div', '', 'row entry');
        const identity = element('div', peer.agent || (peer.gateway ? 'Gateway' : 'Network device'));
        identity.append(element('small', peer.addresses.join(' \u00b7 ')));
        if (peer.mac) identity.append(element('small', peer.mac));
        const status = peer.agent ? 'Agent online' : peer.reachable ? 'Reachable' : 'Recently seen';
        row.append(identity, element('span', status, peer.agent || peer.reachable ? 'good' : ''));
        section.append(row);
      }
      return section;
    }));
  } catch {
    byId('network-message').textContent = 'Could not refresh network devices.';
  }
}
