/* 只通过宿主的 MCP Apps 桥接访问本机数据。 */
const byId = (id) => document.getElementById(id);
const pendingRequests = new Map();
const protocolVersion = '2026-01-26';
let nextRequest = 1;
let hostOrigin = '*';

function post(message) {
  window.parent.postMessage({ jsonrpc: '2.0', ...message }, hostOrigin);
}

function request(method, params, timeout = 15000) {
  const id = nextRequest++;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pendingRequests.delete(id);
      reject(new Error('本机插件响应超时，请重新打开面板。'));
    }, timeout);
    pendingRequests.set(id, { resolve, reject, timer });
    post({ id, method, params });
  });
}

function applyTheme(context) {
  if (['dark', 'light'].includes(context?.theme)) {
    document.documentElement.dataset.theme = context.theme;
  }
}

window.addEventListener('message', (event) => {
  if (event.source !== window.parent || (hostOrigin !== '*' && event.origin !== hostOrigin)) return;
  const message = event.data;
  if (message?.jsonrpc !== '2.0') return;
  if (message.method === 'ui/notifications/host-context-changed') applyTheme(message.params);
  if (message.method === 'ui/resource-teardown' && message.id !== undefined) {
    post({ id: message.id, result: {} });
  }
  const pending = pendingRequests.get(message.id);
  if (!pending) return;
  clearTimeout(pending.timer);
  pendingRequests.delete(message.id);
  if (hostOrigin === '*' && event.origin && event.origin !== 'null') hostOrigin = event.origin;
  if (message.error) pending.reject(new Error(message.error.message || '插件调用失败。'));
  else pending.resolve(message.result);
});

async function call(name, args = {}, timeout) {
  const result = await request('tools/call', { name, arguments: args }, timeout);
  if (result?.isError) throw new Error(result.content?.[0]?.text || '操作失败。');
  if (!result?.structuredContent) throw new Error('本机插件没有返回数据。');
  return result.structuredContent;
}

const personaText = byId('persona-text');
const memoryTitle = byId('memory-title');
const memoryTags = byId('memory-tags');
const memoryBody = byId('memory-body');
const memoryRows = byId('memory-rows');
const memorySearch = byId('memory-search');
const autoMemory = byId('auto-memory');
const confirmDialog = byId('confirm-dialog');
const searchState = { sequence: 0, timer: null, pending: 0, rows: [], query: null, version: null, selection: null };
let autoChange = 0;
let persona = null;
let readingPersona = false;
let selected = null;
let connected = false;
let writing = false;

function status(message = '', error = false) {
  const node = byId('status');
  node.textContent = message;
  node.dataset.error = String(error);
}

async function perform(action) {
  try {
    return await action();
  } catch (error) {
    status(error.message || '操作失败。', true);
  }
}

function confirmAction(title, description, label, destructive = true) {
  byId('confirm-title').textContent = title;
  byId('confirm-description').textContent = description;
  byId('confirm-action').textContent = label;
  byId('confirm-action').classList.toggle('danger', destructive);
  byId('confirm-action').classList.toggle('primary', !destructive);
  confirmDialog.returnValue = 'cancel';
  confirmDialog.showModal();
  return new Promise((resolve) => {
    confirmDialog.addEventListener('close', () => resolve(confirmDialog.returnValue === 'accept'), { once: true });
  });
}

for (const [button, value] of [['cancel-action', 'cancel'], ['confirm-action', 'accept']]) {
  byId(button).addEventListener('click', () => confirmDialog.close(value));
}

function personaChanged() {
  return persona !== null && personaText.value !== persona.text.replace(/\r\n?/g, '\n');
}

function memoryChanged() {
  return memoryTitle.value !== (selected?.title ?? '') || memoryTags.value !== (selected?.tags ?? '')
    || memoryBody.value !== (selected?.body ?? '').replace(/\r\n?/g, '\n');
}

function showPersona(value) {
  persona = value;
  personaText.value = value.text;
  personaText.disabled = false;
  byId('persona-file').textContent = value.filename;
  byId('persona-notice').textContent = '';
  updateControls();
}

// 回到面板或人设栏目时核对磁盘版本，保护正在输入的草稿。
async function refreshPersona() {
  if (!connected || !persona || writing || readingPersona || confirmDialog.open
    || document.hidden || byId('persona').hidden) return;
  const previous = persona;
  readingPersona = true;
  try {
    const current = await call('read_persona', { known_version: previous.version });
    if (previous !== persona || writing || confirmDialog.open) return;
    if (current.unchanged || current.version === previous.version) {
      byId('persona-notice').textContent = '';
    } else if (personaChanged()) {
      byId('persona-notice').textContent = '人设卡已在别处更新。已保留当前草稿，可先复制修改再点“重新加载”。';
    } else {
      showPersona(current);
    }
  } finally {
    readingPersona = false;
  }
}

function updateControls() {
  byId('reload-persona').disabled = !connected || writing;
  byId('save-persona').disabled = writing || !personaChanged() || !personaText.value.trim();
  byId('new-memory').disabled = !connected || writing;
  byId('save-memory').disabled = !connected || writing || !memoryChanged()
    || !memoryTitle.value.trim() || !memoryBody.value.trim();
  byId('delete-memory').disabled = writing;
  byId('delete-memory').hidden = selected === null;
}

async function write(action) {
  if (writing) return;
  writing = true;
  // 写入期间固定表单，避免请求完成时覆盖刚输入的内容。
  for (const input of [personaText, memoryTitle, memoryTags, memoryBody]) input.readOnly = true;
  updateControls();
  try {
    await perform(action);
  } finally {
    writing = false;
    for (const input of [personaText, memoryTitle, memoryTags, memoryBody]) input.readOnly = false;
    updateControls();
  }
}

byId('reload-persona').addEventListener('click', () => perform(async () => {
  if (personaChanged() && !await confirmAction('放弃本次修改？', '重新加载会读取磁盘上的人设卡。', '重新加载')) return;
  await write(async () => {
    showPersona(await call('read_persona'));
    status('已重新加载人设卡。');
  });
}));
byId('save-persona').addEventListener('click', () => {
  if (persona === null || !personaChanged()) return;
  write(async () => {
    showPersona(await call('save_persona', { version: persona.version, text: personaText.value }));
    status('人设已保存。可在下一轮对话中查看效果。');
  });
});

// 标签必须独立匹配，避免把名称相似的自定义标签误认为固定标签。
function isFixedMemory(item) {
  return item?.tags.split(/[,，、]/).some((tag) => tag.trim() === '用户固定') ?? false;
}

function showMemory(item) {
  selected = item;
  memoryTitle.value = item?.title ?? '';
  memoryTags.value = item?.tags ?? '';
  memoryBody.value = item?.body ?? '';
  byId('editor-title').textContent = item ? '编辑记忆' : '新建记忆';
  byId('editor-detail').textContent = item
    ? `${item.origin === 'automatic' ? '自动记录' : '手动保存'} · 更新于 ${new Date(item.updated).toLocaleString('zh-CN')}${isFixedMemory(item) ? ' · 用户固定' : ''}`
    : '填写适用于日常交流或多个项目的偏好与长期约定。';
  updateControls();
  renderRows();
}

async function selectMemory(item) {
  if (writing || (item && selected?.id === item.id && selected.revision === item.revision)) return;
  if (memoryChanged() && !await confirmAction('放弃未保存的记忆？', '当前表单中的改动将被丢弃。', '放弃修改')) return;
  showMemory(item);
  if (item === null) memoryTitle.focus();
  status();
}

function renderRows() {
  memoryRows.replaceChildren();
  if (searchState.rows.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = memorySearch.value.trim() ? '没有匹配的记忆。' : '还没有记忆。';
    memoryRows.append(empty);
    return;
  }
  for (const item of searchState.rows) {
    const row = document.createElement('button');
    row.className = 'row';
    row.type = 'button';
    row.setAttribute('aria-current', String(selected?.id === item.id));
    const heading = document.createElement('strong');
    heading.textContent = item.title;
    const summary = document.createElement('span');
    summary.textContent = item.tags || item.body.slice(0, 90);
    row.append(heading, summary);
    row.addEventListener('click', () => perform(() => selectMemory(item)));
    memoryRows.append(row);
  }
}

// 后台刷新与手动查询共用序号，确保过期结果不会覆盖新的筛选条件。
async function refreshMemory({ background = false } = {}) {
  clearTimeout(searchState.timer);
  searchState.timer = null;
  const sequence = ++searchState.sequence;
  const query = memorySearch.value;
  const autoAtRequest = autoChange;
  searchState.pending += 1;
  try {
    const args = { query };
    if (selected && query.trim()) args.selected_id = selected.id;
    if (background && searchState.query === query && searchState.version) {
      args.known_version = searchState.version;
    }
    const result = await call('list_memories', args);
    if (sequence !== searchState.sequence || (background && (writing || confirmDialog.open))) return;
    if (autoAtRequest === autoChange && !autoMemory.disabled && typeof result.automatic === 'boolean') {
      autoMemory.checked = result.automatic;
    }
    // 外部更新时可能有本地草稿。撤销草稿后，仍要用已同步的列表刷新编辑区。
    const items = result.unchanged ? searchState.rows : result.items;
    if (!result.unchanged) {
      searchState.version = result.version;
      searchState.selection = result.selection ?? null;
    }
    const hiddenItem = searchState.selection;
    const fresh = items.find((item) => item.id === selected?.id)
      ?? (hiddenItem?.id === selected?.id ? hiddenItem : null);
    // 请求期间可能切换选择。只有查过当前编号时，缺失才表示已删除。
    const changed = selected && (fresh ? fresh.revision !== selected.revision
      : !query.trim() || args.selected_id === selected.id);
    const updateEditor = changed && !memoryChanged();
    if (changed && !updateEditor) {
      byId('editor-detail').textContent = fresh
        ? '这条记忆已在别处更新，已保留当前草稿。'
        : '这条记忆已在别处删除，请先复制需要保留的草稿。';
    }
    // 列表未改变时保留节点，避免刷新打断键盘焦点。
    if (!updateEditor && result.unchanged) return;
    if (!updateEditor && searchState.query === query && searchState.rows.length === items.length
      && searchState.rows.every((item, index) => item.id === items[index].id && item.revision === items[index].revision)) return;
    searchState.query = query;
    searchState.rows = items;
    if (updateEditor) showMemory(fresh ?? null);
    else renderRows();
  } finally {
    searchState.pending -= 1;
  }
}

memorySearch.addEventListener('input', () => {
  ++searchState.sequence;
  clearTimeout(searchState.timer);
  searchState.timer = setTimeout(() => perform(refreshMemory), 220);
});
byId('new-memory').addEventListener('click', () => perform(() => selectMemory(null)));
byId('save-memory').addEventListener('click', () => perform(async () => {
  if (!connected || writing || !memoryChanged()) return;
  const current = selected;
  const fields = { title: memoryTitle.value, tags: memoryTags.value, body: memoryBody.value };
  const fixed = isFixedMemory(current);
  if (fixed && !await confirmAction('修改「用户固定」记忆？', current.title, '确认修改')) return;
  await write(async () => {
    const item = current
      ? await call('edit_memory', { ...fields, id: current.id, revision: current.revision, confirm_fixed: fixed })
      : await call('add_memory', fields);
    showMemory(item);
    await refreshMemory();
    status('记忆已保存。');
  });
}));
byId('delete-memory').addEventListener('click', () => perform(async () => {
  if (!selected || writing) return;
  const { id, revision, title } = selected;
  const fixed = isFixedMemory(selected);
  const question = fixed ? '删除「用户固定」记忆？' : '删除这条记忆？';
  if (!await confirmAction(question, title, '删除记忆')) return;
  await write(async () => {
    await call('delete_memory', { id, revision, confirm_fixed: fixed });
    showMemory(null);
    await refreshMemory();
    status('记忆已删除。');
  });
}));
for (const input of [personaText, memoryTitle, memoryTags, memoryBody]) {
  input.addEventListener('input', updateControls);
}

autoMemory.addEventListener('change', () => perform(async () => {
  ++autoChange;
  const next = autoMemory.checked;
  autoMemory.disabled = true;
  try {
    const { enabled } = await call('set_auto_memory', { enabled: next });
    autoMemory.checked = enabled;
    status(enabled ? '自动记忆已开启。' : '自动记忆已关闭。');
  } catch (error) {
    autoMemory.checked = !next;
    throw error;
  } finally {
    ++autoChange;
    autoMemory.disabled = false;
  }
}));

// 配置存在只说明已写入用户文件，是否受信任由 Codex 管理。
const noticeButton = byId('notice-action');
const noticeDetail = byId('notice-detail');
let noticeConfig = null;
let noticeBusy = false;

function showNotices(config) {
  noticeConfig = config;
  const added = config.state === 'configured';
  const custom = config.state === 'custom';
  noticeButton.hidden = custom;
  noticeButton.textContent = added ? '移除提示' : '添加提示';
  noticeDetail.dataset.error = 'false';
  noticeDetail.textContent = custom ? '检测到自定义规则，请在 Codex「设置 → 钩子」中管理。'
    : added ? '已配置。请在「设置 → 钩子」中核对用户配置的 memory_changes，首次使用需点击「信任」。'
      : '未配置。添加后需在 Codex 中信任一次，普通插件升级通常可沿用。';
}

async function refreshNotices() {
  if (!connected || noticeBusy || confirmDialog.open || memoryPanel.hidden || document.hidden) return;
  noticeBusy = noticeButton.disabled = true;
  try {
    showNotices(await call('notice_status'));
  } catch (error) {
    noticeConfig = null;
    noticeButton.hidden = false;
    noticeButton.textContent = '重试读取';
    noticeDetail.dataset.error = 'true';
    noticeDetail.textContent = error.message;
  } finally {
    noticeBusy = noticeButton.disabled = false;
  }
}

noticeButton.addEventListener('click', () => perform(async () => {
  if (noticeBusy || writing) return;
  if (!noticeConfig) return refreshNotices();
  const { state, version } = noticeConfig;
  if (state === 'custom') return;
  const add = state === 'missing';
  const details = add
    ? '将在用户 hooks.json 中添加 UserPromptSubmit 规则。发消息时仅把会话编号交给 dragon_memory 的 memory_changes。人设改动行、变更记忆的标题和短正文可进入各聊天的模型上下文，合计最多 400 字符。预览不按内容过滤。添加独立标签「仅检索」或「私密」可隐藏该条记忆的预览。升级后同名工具的实现可能变化。首次使用请到「设置 → 钩子」审阅并信任。'
    : '将从用户 hooks.json 中移除这条规则，保留其他钩子、记忆和人设。停用或卸载插件前建议先移除。';
  if (!await confirmAction(add ? '添加记忆变更提示？' : '移除记忆变更提示？',
    details, add ? '添加配置' : '移除配置', !add)) return;
  noticeBusy = noticeButton.disabled = true;
  try {
    showNotices(await call('configure_notices', { add, version }));
    status('配置已更新。请在 Codex「设置 → 钩子」中重新加载钩子。');
  } catch (error) {
    noticeConfig = null;
    noticeDetail.textContent = error.message;
    noticeDetail.dataset.error = 'true';
    noticeButton.textContent = '重新读取';
  } finally {
    noticeBusy = noticeButton.disabled = false;
  }
}));

const tabs = [byId('persona-tab'), byId('memory-tab'), byId('history-tab')];
const memoryPanel = byId('memory');
const pluginVersion = document.querySelector('main').dataset.version;
const updateButton = byId('update-button');
const updateDialog = byId('update-dialog');
let availableUpdate = null;
let installingUpdate = false;
let updateCheckBusy = false;
let updatePoll = null;

// 面板连接和聊天连接可能不同，本机诊断结果独立于 GitHub 检查状态。
function showConnection(info) {
  const installed = info.installed || '未确认';
  byId('installed-version').textContent = `面板连接 ${info.running} · 已启用 ${installed}`;
  byId('connection-notice').textContent = info.needs_refresh
    ? `面板连接 ${info.running}，已启用 ${installed}。${info.message}`
    : info.message;
}

// 安全报告只显示在面板内。告警独立于网络更新状态，切换栏目不会将它清掉。
function showStartupReport(warnings) {
  const alert = byId('security-alert');
  const summary = byId('security-summary');
  if (!Array.isArray(warnings)) return;
  alert.hidden = !warnings.length;
  summary.textContent = warnings.length
    ? '启动安全检查需要处理，请查看面板顶部提示。'
    : '版本 ' + pluginVersion + ' 启动时未发现异常 · 已核对本机服务配置和插件文件';
  alert.textContent = warnings.length
    ? '启动安全检查提醒。' + warnings.join('') +
      '如已启用记忆变更提示，请先在 Codex「设置 → 钩子」暂停 memory_changes。核对同名服务和安装来源，必要时从可信安装包重装，再重启 Codex 复查。'
    : '';
}

// 发布说明按纯文本插入，GitHub 上的内容不能生成面板元素。
function displayReleaseNotes(container, releases) {
  container.replaceChildren();
  for (const release of releases) {
    const heading = document.createElement('h3');
    heading.textContent = `版本 ${release.version}`;
    const notes = document.createElement('p');
    notes.textContent = release.notes;
    container.append(heading, notes);
  }
}

async function loadUpdateHistory() {
  const { items } = await call('update_history');
  const list = byId('history-rows');
  list.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = '目前没有正式发布的更新记录。';
    list.append(empty);
  }
  for (const item of items) {
    const entry = document.createElement('details');
    entry.className = 'history-entry';
    const summary = document.createElement('summary');
    const published = item.published_at ? new Date(item.published_at).toLocaleDateString('zh-CN') : '';
    summary.textContent = `版本 ${item.version}${published ? ` · ${published}` : ''}`;
    const notes = document.createElement('div');
    notes.className = 'release-notes';
    const body = document.createElement('p');
    body.textContent = item.notes;
    notes.append(body);
    if (item.installed_at) {
      const installed = document.createElement('p');
      installed.textContent = `本机安装于 ${new Date(item.installed_at).toLocaleString('zh-CN')}`;
      notes.append(installed);
    }
    entry.append(summary, notes);
    list.append(entry);
  }
}

// 首次打开、回到页面和手动重试共用检查状态，检查期间保持面板可用。
async function checkForUpdate(refresh = true) {
  if (!connected || installingUpdate || updateCheckBusy || updateDialog.open) return;
  updateCheckBusy = true;
  clearTimeout(updatePoll);
  updateButton.disabled = true;
  updateButton.textContent = '检查更新中…';
  try {
    const state = await call('check_updates', { refresh });
    if (state.connection) showConnection(state.connection);
    showStartupReport(state.startup_warnings);
    if (state.checking || state.startup_warnings === null) {
      updatePoll = setTimeout(() => checkForUpdate(false), 450);
      return;
    }
    availableUpdate = state.update ? { ...state.update, current: state.current } : null;
    updateButton.disabled = !availableUpdate && !state.error;
    updateButton.classList.toggle('primary', Boolean(availableUpdate));
    updateButton.textContent = availableUpdate ? '可更新' : state.error ? '重试检查' : '已是最新';
    byId('update-status').textContent = state.error || '';
    if (!byId('history').hidden) perform(loadUpdateHistory);
  } catch (error) {
    availableUpdate = null;
    updateButton.disabled = false;
    updateButton.classList.remove('primary');
    updateButton.textContent = '重试检查';
    byId('update-status').textContent = error.message;
  } finally {
    updateCheckBusy = false;
  }
}

updateButton.addEventListener('click', () => {
  if (!availableUpdate) return checkForUpdate();
  byId('update-title').textContent = `更新到 ${availableUpdate.version}`;
  byId('update-versions').textContent = `当前版本 ${availableUpdate.current} → ${availableUpdate.version}`;
  displayReleaseNotes(byId('update-notes'), availableUpdate.releases);
  byId('install-status').textContent = '';
  byId('install-status').dataset.error = 'false';
  updateDialog.showModal();
});
byId('cancel-update').addEventListener('click', () => updateDialog.close());
updateDialog.addEventListener('cancel', (event) => {
  if (installingUpdate) event.preventDefault();
});
byId('install-update').addEventListener('click', async () => {
  if (!availableUpdate || installingUpdate) return;
  installingUpdate = true;
  const accepted = availableUpdate;
  const installStatus = byId('install-status');
  byId('cancel-update').disabled = true;
  byId('install-update').disabled = true;
  installStatus.dataset.error = 'false';
  installStatus.textContent = '正在下载并安装更新…';
  try {
    const result = await call('install_update', { commit: accepted.commit }, 75000);
    availableUpdate = null;
    updateDialog.close();
    showConnection(result.connection);
    byId('update-status').textContent = '更新已安装。';
    updateButton.textContent = '已是最新';
    updateButton.disabled = true;
    updateButton.classList.remove('primary');
    await perform(loadUpdateHistory);
  } catch (error) {
    installStatus.dataset.error = 'true';
    installStatus.textContent = error.message;
  } finally {
    installingUpdate = false;
    byId('cancel-update').disabled = false;
    byId('install-update').disabled = false;
  }
});
// 面板重新可见或获得焦点时只同步当前栏目，停留期间不轮询。
function refreshVisiblePanel() {
  if (document.hidden) return;
  checkForUpdate();
  perform(refreshPersona);
  refreshNotices();
  if (connected && !memoryPanel.hidden && !writing && !confirmDialog.open
    && searchState.timer === null && !searchState.pending) {
    perform(() => refreshMemory({ background: true }));
  }
}

window.addEventListener('focus', refreshVisiblePanel);
document.addEventListener('visibilitychange', refreshVisiblePanel);
window.addEventListener('pageshow', (event) => {
  if (event.persisted) refreshVisiblePanel();
});

function selectTab(tab) {
  for (const item of tabs) {
    const active = item === tab;
    item.setAttribute('aria-selected', String(active));
    item.tabIndex = active ? 0 : -1;
    byId(item.getAttribute('aria-controls')).hidden = !active;
  }
  status();
  if (connected && tab === tabs[0]) perform(refreshPersona);
  if (connected && tab === tabs[1]) {
    refreshNotices();
    perform(refreshMemory);
  }
  if (connected && tab === tabs[2]) {
    perform(loadUpdateHistory);
    checkForUpdate();
  }
}
byId('notice-link').addEventListener('click', () => {
  selectTab(tabs[1]);
  tabs[1].focus();
});
for (const [index, tab] of tabs.entries()) {
  tab.addEventListener('click', () => selectTab(tab));
  tab.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const offset = event.key === 'ArrowLeft' ? -1 : 1;
    const nextIndex = (index + offset + tabs.length) % tabs.length;
    const target = tabs[event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : nextIndex];
    selectTab(target);
    target.focus();
  });
}

updateControls();
perform(async () => {
  const host = await request('ui/initialize', {
    appInfo: { name: 'dragon-memory', version: pluginVersion },
    appCapabilities: { availableDisplayModes: ['inline', 'fullscreen'] },
    protocolVersion,
  });
  applyTheme(host?.hostContext);
  post({ method: 'ui/notifications/initialized' });
  connected = true;
  updateControls();
  refreshNotices();
  checkForUpdate();
  const [card, settings] = await Promise.all([call('read_persona'), call('get_auto_memory')]);
  showPersona(card);
  autoMemory.checked = settings.enabled;
  autoMemory.disabled = false;
  status();
  if (!memoryPanel.hidden && searchState.query === null && !searchState.pending) await refreshMemory();
});
