let softwareData;
let softwareVersion = 0;
let softwareBusy = false;
const packagesChosen = new Set();
const devicesChosen = new Set();

function choice(label, key, group, onchange) {
  const box = element('input','');
  box.type = 'checkbox';
  box.value = key;
  box.checked = group.has(key);
  box.onchange = () => {
    if (box.checked) group.add(key);
    else group.delete(key);
    onchange();
  };
  const wrapper = element('label',label);
  wrapper.prepend(box);
  return wrapper;
}

function renderTargets() {
  const {devices, catalog, paused} = softwareData;
  let missing = 0;
  let skipped = 0;
  const rows = devices.map(device => {
    const line = element('div','','entry');
    const pick = choice(device.display_name ? device.display_name + ' · ' + device.id : device.id,device.id,devicesChosen,renderTargets);
    pick.querySelector('input').disabled = !device.updated || !!device.error;
    line.append(pick,element('span',device.online ? 'Online' : 'Offline',device.online ? 'good' : 'warn'));
    if (!device.updated || device.error) {
      line.append(element('small',device.error || 'Install the updated agent to check applications'));
      return line;
    }
    if (device.cost && device.cost !== 'legacy') {
      line.append(element('small',device.cost === 'unrestricted' ? 'Unrestricted connection' :
        'Downloads paused - connection cost ' + device.cost));
    }
    const available = device.present.map(key => catalog[key]).filter(Boolean);
    line.append(element('small','Installed from catalog · ' + (available.join(', ') || 'None detected')));
    for (const key of packagesChosen) {
      const present = device.present.includes(key);
      const supported = device.manager && device.supported.includes(key);
      const status = present ? 'Installed · skip' : supported ? 'Missing' : 'Installer unavailable';
      line.append(element('small',catalog[key] + ' · ' + status,present ? 'good' : 'warn'));
      if (devicesChosen.has(device.id)) {
        if (present) skipped++;
        else if (supported) missing++;
      }
    }
    return line;
  });
  byId('app-targets').replaceChildren(...rows);
  byId('schedule').disabled = !missing || softwareBusy;
  byId('app-summary').textContent = devices.length + ' devices · ' + missing + ' missing · ' + skipped +
    ' already installed' + (paused ? ' · Deployment agent paused' : '');
}

function inventoryView() {
  const device = softwareData.devices.find(d => d.id === byId('inventory-device').value);
  if (!device) return;
  const text = byId('inventory-search').value.toLowerCase();
  const filter = byId('inventory-filter').value;
  const names = Object.keys(device.apps).sort().filter(name =>
    name.toLowerCase().includes(text) && (filter === 'all' || device[filter].includes(name)));
  byId('inventory-count').textContent = names.length + ' shown · ' + (device.coverage || device.error || 'Waiting for agent');
  byId('reviewed').disabled = !device.additions.length;
  byId('inventory-list').replaceChildren(...names.map(name => {
    const line = element('div','','row entry');
    line.append(element('span',name),element('small',device.apps[name]));
    if (device.flagged.includes(name)) line.append(element('span','Flagged','warn'));
    if (device.additions.includes(name)) line.append(element('span','New','good'));
    return line;
  }));
}

function renderSoftware(first) {
  const {devices, catalog, terms, jobs} = softwareData;
  if (first) {
    byId('rule-list').value = terms.join('\n');
    byId('catalog').replaceChildren(...Object.entries(catalog).map(([id,name]) =>
      choice(name,id,packagesChosen,renderTargets)));
  }
  renderTargets();
  const picker = byId('inventory-device');
  const previous = picker.value;
  picker.replaceChildren(...devices.map(d => new Option(d.id,d.id)));
  if (devices.some(d => d.id === previous)) picker.value = previous;
  byId('app-health').replaceChildren(...devices.map(d => {
    const row = element('div','','entry');
    row.append(element('strong',d.id),element('div',d.antivirus));
    row.append(element('small',d.refreshing ? 'Refresh pending' : d.updated ? new Date(d.updated*1000).toLocaleString() : 'Awaiting report'));
    const details = element('button',d.flagged.length + ' flagged · ' + d.additions.length + ' new',d.flagged.length ? 'warn' : 'good');
    details.onclick = () => {
      picker.value = d.id;
      byId('inventory-filter').value = d.flagged.length ? 'flagged' : 'additions';
      byId('inventory-search').value = '';
      inventoryView();
      picker.scrollIntoView({block:'center'});
    };
    row.append(details);
    return row;
  }));
  byId('install-jobs').replaceChildren(...jobs.map(job => {
    const line = element('div',job.device + ' · ' + catalog[job.package] + ' · ' + job.status,'row entry');
    line.append(element('small',new Date(job.due*1000).toLocaleString()));
    if (job.status === 'scheduled') {
      const cancel = element('button','Cancel','secondary');
      cancel.onclick = () => softwareAction('cancel/' + job.id);
      line.append(cancel);
    }
    return line;
  }));
  if (!jobs.length) byId('install-jobs').textContent = 'No installations scheduled.';
  inventoryView();
}

async function loadSoftware() {
  const ticket = ++softwareVersion;
  try {
    const data = await api('software');
    if (ticket !== softwareVersion) return;
    const first = !softwareData;
    softwareData = data;
    renderSoftware(first);
    const hosts = byId('pair-host');
    const selected = hosts.value || location.hostname;
    const network = await api('network');
    const options = network.links.flatMap(link =>
      link.host.map(ip => new Option(link.kind + ' - ' + ip, ip)));
    hosts.replaceChildren(...options);
    if (options.some(option => option.value === selected)) hosts.value = selected;
  } catch (error) {
    byId('schedule-result').textContent = error.message;
  }
}

async function softwareAction(path, body = {}) {
  if (softwareBusy) return;
  softwareBusy = true;
  byId('schedule').disabled = true;
  try {
    const data = await api('software/' + path, body);
    byId('schedule-result').textContent = data.summary ? data.summary.join('\n') : data.status;
    if (path === 'schedule') devicesChosen.clear();
    await loadSoftware();
  } catch (error) {
    byId('schedule-result').textContent = error.message;
  } finally {
    softwareBusy = false;
    if (softwareData) renderTargets();
  }
}

byId('all-targets').onclick = () => {
  const targets = [...document.querySelectorAll('#app-targets input:enabled')];
  const select = targets.some(box => !box.checked);
  devicesChosen.clear();
  if (select) targets.forEach(box => devicesChosen.add(box.value));
  renderTargets();
};
byId('inventory-refresh').onclick = () => softwareAction('refresh');
byId('save-policy').onclick = () => softwareAction('policy',{terms:byId('rule-list').value.split('\n')});
byId('reviewed').onclick = () => softwareAction('review?device=' + encodeURIComponent(byId('inventory-device').value));
for (const id of ['inventory-search','inventory-device','inventory-filter']) byId(id).oninput = inventoryView;
byId('schedule').onclick = () => {
  const input = byId('install-time');
  if (!input.reportValidity()) return;
  const when = input.value ? new Date(input.value) : null;
  if (when && when <= new Date()) {
    byId('schedule-result').textContent = 'Choose a future time or leave the field blank.';
    return;
  }
  softwareAction('schedule',{devices:[...devicesChosen],packages:[...packagesChosen],when:when?.toISOString()});
};
setInterval(() => { if (!byId('software').hidden && !softwareBusy) loadSoftware(); },10000);

byId('pair-host').onchange = () => { byId('pair-details').hidden = true; };
byId('pair-custom-url').oninput = () => { byId('pair-details').hidden = true; };
byId('pair-code').onclick = async () => {
  const custom = byId('pair-custom-url').value.trim();
  const host = custom || byId('pair-host').value;
  try {
    const result = await api('pairing?address=' + encodeURIComponent(host), {});
    byId('pair-value').value = result.code;
    const link = byId('agent-link');
    link.href = result.download_url || ('http://' + host + ':5000/SmartLab-Agent.exe');
    link.textContent = link.href;
    byId('pair-status').textContent = 'Paste this private code into the Windows agent within 10 minutes. One use per computer.';
    byId('pair-details').hidden = false;
    setTimeout(() => {
      if (byId('pair-value').value === result.code) {
        byId('pair-value').value = '';
        byId('pair-details').hidden = true;
        byId('pair-status').textContent = 'Code expired.';
      }
    },600000);
  } catch (error) { byId('pair-status').textContent = error.message; }
};
byId('pair-copy').onclick = async () => {
  byId('pair-value').select();
  if (navigator.clipboard) await navigator.clipboard.writeText(byId('pair-value').value);
  else document.execCommand('copy');
};
