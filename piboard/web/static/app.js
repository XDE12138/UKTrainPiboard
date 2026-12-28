/* PiBoard 控制台 — 原生 JS，低开销运行在 Pi Zero 2 W 上。 */
/* global DEFAULT_APP_ID */

let ws = null;
let reconnectTimer = null;
let settingsTimer = null;
let statusTimer = null;

let state = {};
let sources = {};
let deviceStatus = {};
let activePage = 'content';
let wsConnected = false;
let autoWeatherLocationTried = false;

const openSources = new Set();
const openPages = new Set();
const dirtyForms = new Set();

const PAGE_CARDS = [
  { id: 'overview', title: '概览', source: 'mock', preset: 'overview',
    desc: '概览和低功耗轮播共用刷新间隔。' },
  { id: 'train', title: '列车', source: 'train',
    desc: '输入三位车站代码，如 BHM。留空目的地可查看所有方向。' },
  { id: 'weather', title: '天气', source: 'weather',
    desc: '默认使用 Open-Meteo，填写 API Key 后使用 OpenWeatherMap。' },
  { id: 'calendar', title: '日程', source: 'calendar',
    desc: '私人 iCal 日历；未配置时显示演示日程。' },
  { id: 'custom', title: '自定义', source: 'custom',
    desc: '自行编辑标题、内容行和滚动文字。' },
];

const SOURCE_META = {
  mock:     { title: '总览 / 轮播', desc: '聚合已配置的数据源；演示内容会单独标记。' },
  train:    { title: '列车数据', desc: '英国铁路出发时刻、站台和替代巴士。' },
  weather:  { title: '天气数据', desc: '默认使用 Open-Meteo，OpenWeatherMap 需要 API Key。' },
  calendar: { title: '日程数据', desc: '读取 iCal 日历；未配置时使用演示数据。' },
  custom:   { title: '自定义文本', desc: '完全手动编辑的一页内容。' },
};

const FIELD_LABELS = {
  preset: '预设内容',
  cycle_presets: '低功耗轮播页面',
  refresh_interval_sec: '刷新 / 轮播间隔（秒）',
  station_crs: '出发站 CRS',
  destination_crs: '目的地 CRS（可选）',
  data_source: '数据来源',
  api_key: 'API Key',
  city: '城市',
  units: '单位',
  ical_url: 'iCal 地址',
  lookahead_days: '未来天数',
  header_left: '左上角',
  header_right: '右上角',
  title: '主标题',
  title_color: '标题颜色',
  subtitle: '副标题',
  rows: '内容行',
  footer: '底部来源',
  status_text: '状态文字',
  status_color: '状态颜色',
  ticker: '底部信息栏',
};

const OPTION_LABELS = {
  overview: '概览',
  train: '列车',
  weather: '天气',
  calendar: '日程',
  cycle: '低功耗轮播',
  auto: '当前位置',
  manual: '手动城市',
  mock: '演示数据',
  trainiac: 'Trainiac（仅个人非商业使用）',
  huxley2: 'Huxley2',
  transportapi: 'TransportAPI',
  metric: '摄氏 / 公制',
  imperial: '华氏 / 英制',
  amber: '琥珀色',
  green: '绿色',
  white: '白色',
  orange: '橙色',
  red: '红色',
};

// ---------------------------------------------------------------------------
// State helpers
// ---------------------------------------------------------------------------

function getActiveApp() {
  return state.current_app || DEFAULT_APP_ID || 'uk_station';
}

function getUkState() {
  return (state.apps || {}).uk_station || {};
}

function getActiveAppState() {
  return (state.apps || {})[getActiveApp()] || {};
}

function getLayout() {
  return getUkState().layout || 'single';
}

function getSlots() {
  return getUkState().slots || [];
}

function getAppSettings() {
  return getUkState().app_settings || {};
}

function getDeviceSettings() {
  return state.device_settings || {};
}

function formKey(scope, sid) {
  return `${scope}:${sid}`;
}

function sourceTitle(sid) {
  return SOURCE_META[sid]?.title || sources[sid]?.display_name || sid;
}

function layoutLabel(layout) {
  return { single: '单页', dual: '双栏', carousel: '轮播' }[layout] || layout;
}

function slotLabel(sid) {
  const map = { mock: '总览 / 轮播', train: '列车', weather: '天气', calendar: '日程', custom: '自定义' };
  return map[sid] || sid || '-';
}

function optionLabel(option) {
  if (typeof option === 'object') return option.label || option.value;
  return OPTION_LABELS[option] || option;
}

function optionValue(option) {
  return typeof option === 'object' ? option.value : option;
}

function fieldLabel(key, def) {
  return FIELD_LABELS[key] || def.label || key;
}

function hasDirtyForms(prefix = '') {
  return Array.from(dirtyForms).some(k => !prefix || k.startsWith(prefix));
}

function markDirtyFromElement(el) {
  const key = el?.dataset?.formKey;
  if (key) dirtyForms.add(key);
}

// ---------------------------------------------------------------------------
// API and notifications
// ---------------------------------------------------------------------------

async function apiRequest(url, options = {}) {
  const opts = {...options};
  opts.headers = {...(opts.headers || {})};
  if (opts.body && typeof opts.body !== 'string') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, opts);
  const text = await resp.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); }
    catch (_) { data = {message: text}; }
  }
  if (!resp.ok || data.error) {
    const error = new Error(data.error || data.message || `请求失败：${resp.status}`);
    error.status = resp.status;
    error.data = data;
    throw error;
  }
  return data;
}

let notifTimer = null;
function showNotif(message, type = '') {
  const el = document.getElementById('notif');
  if (!el) return;
  el.textContent = message;
  el.className = type;
  el.style.display = 'block';
  clearTimeout(notifTimer);
  notifTimer = setTimeout(() => { el.style.display = 'none'; }, type === 'error' ? 7000 : 4000);
}

async function runButtonAction(button, loadingText, action) {
  const oldContent = button?.innerHTML;
  const oldMinWidth = button?.style.minWidth;
  if (button) {
    button.style.minWidth = `${button.getBoundingClientRect().width}px`;
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    button.textContent = loadingText;
  }
  try {
    await action();
  } catch (err) {
    showNotif(err.message || '操作失败', 'error');
  } finally {
    if (button) {
      button.disabled = false;
      button.innerHTML = oldContent;
      button.style.minWidth = oldMinWidth;
      button.removeAttribute('aria-busy');
    }
  }
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------

const pageScrollPositions = new Map();
function navigate(pageId) {
  const content = document.querySelector('.content');
  pageScrollPositions.set(activePage, content?.scrollTop || 0);
  activePage = pageId;
  document.querySelectorAll('.page').forEach(page => {
    page.classList.toggle('active', page.id === `page-${pageId}`);
  });
  document.querySelectorAll('.nav-item[data-page]').forEach(item => {
    item.classList.toggle('active', item.dataset.page === pageId);
    if (item.dataset.page === pageId) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  });
  if (content) content.scrollTop = pageScrollPositions.get(pageId) || 0;
  if (pageId === 'status') loadDeviceStatus();
}

// ---------------------------------------------------------------------------
// Loading and websocket
// ---------------------------------------------------------------------------

async function bootstrap() {
  try {
    const [stateData, sourcesData, statusData] = await Promise.all([
      apiRequest('/api/state'),
      apiRequest('/api/sources'),
      apiRequest('/api/device-status'),
    ]);
    state = stateData;
    sources = sourcesData;
    deviceStatus = statusData;
    renderAll();
    document.getElementById('load-state').hidden = true;
    ensureAutoWeatherLocation();
  } catch (err) {
    const notice = document.getElementById('load-state');
    notice.hidden = false;
    notice.classList.add('error');
    document.getElementById('load-message').textContent = '控制台数据未能载入，请重新连接设备。';
    notice.querySelector('button').hidden = false;
    showNotif(err.message || '初始化失败', 'error');
  }
  connectWS();
  statusTimer = setInterval(loadDeviceStatus, 10000);
}

async function loadSources(render = true) {
  if (hasDirtyForms()) {
    showNotif('有未保存的修改，保存后再重新加载。', 'warn');
    return;
  }
  sources = await apiRequest('/api/sources');
  if (render) {
    renderDisplaySummary();
    renderCyclePanel();
    renderPageCards();
    renderSourceList();
    renderSlots();
  }
  ensureAutoWeatherLocation();
}

async function loadDeviceStatus() {
  try {
    deviceStatus = await apiRequest('/api/device-status');
    renderStatus();
  } catch (err) {
    deviceStatus = {};
    renderStatus();
    showNotif(err.message || '设备状态读取失败', 'error');
  }
}

function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    wsConnected = true;
    setBadge(true);
    clearTimeout(reconnectTimer);
  };
  ws.onclose = () => {
    wsConnected = false;
    setBadge(false);
    reconnectTimer = setTimeout(connectWS, 3000);
  };
  ws.onerror = () => ws.close();
  ws.onmessage = evt => {
    try {
      const msg = JSON.parse(evt.data);
      handleWSMessage(msg);
    } catch (_) {}
  };
}

function handleWSMessage(msg) {
  if (msg.type === 'state') {
    state = msg.data || {};
    applyStateToUI();
    return;
  }
  if (msg.type === 'current_app_changed') {
    state.current_app = msg.current_app;
    applyStateToUI();
    return;
  }
  if (msg.type === 'app_layout_changed' || msg.type === 'app_settings_changed') {
    // Match only a registered own entry, without coercing a message into a property key.
    const entry = Object.entries(state.apps || {}).find(([id]) => id === msg.app_id);
    if (!entry || !entry[1] || typeof entry[1] !== 'object') return;
    const appSt = entry[1];
    if (msg.type === 'app_layout_changed') {
      appSt.layout = msg.layout;
      appSt.slots = msg.slots;
    } else {
      appSt.app_settings = {...(appSt.app_settings || {}), ...msg.app_settings};
    }
    applyStateToUI();
    return;
  }
  if (msg.type === 'device_settings_changed') {
    state.device_settings = {...(state.device_settings || {}), ...msg.device_settings};
    applyStateToUI();
    return;
  }
  if (msg.type === 'source_config_changed') {
    if (!hasDirtyForms()) loadSources(true).catch(() => {});
    else showNotif('后台数据已更新，当前编辑内容未被打断。', 'warn');
  }
}

function setBadge(connected) {
  const badge = document.getElementById('ws-badge');
  const label = document.getElementById('ws-label');
  badge?.classList.toggle('ok', connected);
  if (label) label.textContent = connected ? '控制台已连接' : '控制台已断开';
  renderStatus();
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function renderAll() {
  renderDisplaySummary();
  renderCyclePanel();
  renderPageCards();
  updatePageSelection();
  renderSourceList();
  renderSettings();
  renderSlots();
  renderStatus();
  updateAppSwitcher();
}

function applyStateToUI() {
  renderDisplaySummary();
  renderSettings();
  renderSlots();
  renderStatus();
  updateAppSwitcher();
  updatePageSelection();
}

function updatePageSelection() {
  if (!document.getElementById('page-cards')) return;
  PAGE_CARDS.forEach(card => {
    const el = document.querySelector(`.page-card[data-card="${card.id}"]`);
    if (!el) return;
    const current = isCurrentPage(card);
    el.classList.toggle('is-current', current);
    el.querySelector('.current-label').hidden = !current;
    el.querySelector('[data-action="set-current-page"]').hidden = current;
    el.querySelector('.row-detail').textContent = pageDetail(card);
  });
}

function renderDisplaySummary() {
  const el = document.getElementById('display-summary');
  if (!el) return;
  const config = sources.mock?.config || {};
  const app = getAppSettings();
  const device = getDeviceSettings();
  const station = getActiveApp() === 'uk_station';
  const single = getLayout() === 'single';
  const slots = getSlots().map(sid => sid === 'mock' ? optionLabel(config.preset || 'overview') : slotLabel(sid));
  const cycling = station && single && getSlots()[0] === 'mock' && config.preset === 'cycle';
  const name = !station ? appLabel(getActiveApp()) : single ? slots[0] : layoutLabel(getLayout());
  const details = [device.orientation === 'portrait' ? '竖屏' : '横屏'];
  if (station) {
    details.unshift(app.language === 'en' ? '经典英文' : '中英融合');
    if (!single) details.unshift(slots.join(' / '));
    else if (cycling) details.unshift(`每 ${config.refresh_interval_sec ?? 60} 秒切换`);
    else details.unshift('单页');
    if (!cycling || app.animations_enabled) details.push(app.animations_enabled ? '动画开启' : '低功耗');
  }
  el.innerHTML = `<strong class="display-name">${esc(name || '等待设置')}</strong>
    <div class="display-info">${details.map(d => `<span>${esc(d)}</span>`).join('')}</div>`;
}

function renderCyclePanel() {
  const el = document.getElementById('cycle-panel');
  if (!el || dirtyForms.has(formKey('cycle', 'mock'))) return;
  const info = sources.mock || {};
  const schema = info.schema || {};
  const cfg = info.config || {};
  el.innerHTML = `
    <div class="panel">
      <div class="card-head">
        <div>
          <h3 class="card-title">低功耗轮播</h3>
          <div class="card-subtitle">静态页面按间隔切换</div>
        </div>
        <div class="btn-row">
          <button class="btn btn-outline btn-sm" data-action="save-cycle">保存设置</button>
          <button class="btn btn-primary btn-sm" data-action="enable-cycle">启用轮播</button>
        </div>
      </div>
      <div class="card-body">
        <div class="field-row">
          ${renderField('mock', 'refresh_interval_sec', schema.refresh_interval_sec || {type:'number', default:60}, cfg, 'cycle')}
          ${renderField('mock', 'cycle_presets', schema.cycle_presets || {type:'multi_select', options:['overview','train','weather','calendar']}, cfg, 'cycle')}
        </div>
      </div>
    </div>`;
}

function renderPageCards() {
  const el = document.getElementById('page-cards');
  if (!el || hasDirtyForms('page:')) return;
  el.innerHTML = PAGE_CARDS.map(card => renderPageCard(card)).join('');
}

const pageSymbols = {
  overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  train: '<rect x="5" y="2" width="14" height="16" rx="4"/><path d="M5 6h14M5 12h14M9 15h.1m5.9 0h.1M9 18l-3 4m9-4 3 4M12 6v6"/>',
  weather: '<path d="M6 13a5 5 0 1 1 8-6M9 1v1M1 9h1M3 3l1 1m11-1-1 1M9 21a4 4 0 1 1 1-7.9 5.5 5.5 0 0 1 10.5 1.3A3.4 3.4 0 0 1 19 21Z"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18M8 14h2m4 0h2M8 17h2"/>',
  custom: '<path d="M4 8V4h16v4M12 4v16m-4 0h8"/>',
};

function pageDetail(card) {
  const cfg = sources[card.source]?.config || {};
  switch (card.id) {
    case 'overview': return getAppSettings().overview_rail === false ? '天气、日程' : '天气、日程与列车';
    case 'train': return [cfg.station_crs, cfg.destination_crs].filter(Boolean).join(' → ') || '未设置车站';
    case 'weather': return cfg.location_mode === 'auto' ? '自动定位' : cfg.city || '未设置城市';
    case 'calendar': return `未来 ${cfg.lookahead_days ?? 3} 天`;
    case 'custom': return cfg.title || '未命名';
  }
}

function renderPageCard(card) {
  const info = sources[card.source] || {};
  const current = isCurrentPage(card);
  const open = openPages.has(card.id);
  const id = card.id;
  return `
    <article class="page-card${current ? ' is-current' : ''}" data-card="${id}">
      <div class="page-row">
        <svg class="page-symbol" viewBox="0 0 24 24" aria-hidden="true">${pageSymbols[id]}</svg>
        <h3 class="card-title">${esc(card.title)}</h3>
        <span class="row-detail">${esc(pageDetail(card))}</span>
        <span class="draft" hidden>未保存</span>
        <span class="current-label" ${current ? '' : 'hidden'}>当前显示</span>
        <button class="btn btn-sm switch-page" data-action="set-current-page" data-page-card="${id}"
          aria-label="切换到${card.title}" ${current ? 'hidden' : ''}>切换<span>显示</span></button>
        <button class="btn btn-sm btn-ghost edit-page" data-action="toggle-page" data-page-card="${id}"
          aria-label="编辑${card.title}" aria-expanded="${open}" aria-controls="editor-${id}">
          编辑<img class="ui-icon chevron" src="/static/icons/chevron-right.svg" alt="">
        </button>
      </div>
      <div class="editor" id="editor-${id}" ${open ? '' : 'hidden'}>
        <p class="page-desc">${esc(card.desc)}</p>
        <div class="editor-fields">${renderPageForm(card, info.schema || {}, info.config || {})}</div>
        <button class="btn btn-primary" data-action="save-page" data-page-card="${id}">保存并刷新</button>
      </div>
    </article>`;
}

function updateDrafts() {
  for (const card of PAGE_CARDS) {
    const label = document.querySelector(`[data-card="${card.id}"] .draft`);
    if (label) label.hidden = !dirtyForms.has(formKey('page', card.source));
  }
}

function renderPageForm(card, schema, cfg) {
  if (card.id === 'overview') {
    return `
      ${renderField('mock', 'refresh_interval_sec', schema.refresh_interval_sec || {type:'number', default:60}, cfg, 'page')}`;
  }
  if (card.source === 'weather') {
    return renderWeatherForm(card.source, schema, cfg, 'page');
  }
  const fields = orderedFields(card.source, schema);
  if (!fields.length) {
    return '<p class="page-desc">这个页面没有可编辑配置。</p>';
  }
  const notice = card.source === 'train' ? trainSourceNotice() : '';
  return `${notice}${fields.map(key => renderField(card.source, key, schema[key], cfg, 'page')).join('')}`;
}

function renderSourceList() {
  const el = document.getElementById('source-list');
  if (!el || hasDirtyForms('source:')) return;
  el.innerHTML = Object.entries(sources).map(([sid, info]) => {
    const meta = SOURCE_META[sid] || {title: info.display_name || sid, desc: ''};
    const open = openSources.has(sid) ? ' open' : '';
    return `
      <article class="source-card${open}" data-source="${sid}">
        <button class="card-head source-toggle" data-action="toggle-source" data-source="${sid}" aria-expanded="${openSources.has(sid)}" aria-controls="source-body-${sid}">
          <span>
            <span class="card-title">${esc(meta.title)}</span>
            <span class="card-subtitle">${esc(meta.desc)}</span>
          </span>
          <img class="ui-icon chevron" src="/static/icons/chevron-right.svg" alt="">
        </button>
        <div class="source-body" id="source-body-${sid}">
          ${renderSourceForm(sid, info)}
          <div class="btn-row">
            <button class="btn btn-primary btn-sm" data-action="save-source" data-source="${sid}">保存并刷新</button>
            <button class="btn btn-outline btn-sm" data-action="refresh-source" data-source="${sid}">只刷新</button>
          </div>
        </div>
      </article>`;
  }).join('');
}

function renderSourceForm(sid, info) {
  const schema = info.schema || {};
  const cfg = info.config || {};
  if (sid === 'weather') {
    return renderWeatherForm(sid, schema, cfg, 'source');
  }
  const fields = orderedFields(sid, schema);
  if (!fields.length) return '<p class="page-desc">这个数据源没有可编辑配置。</p>';
  const notice = sid === 'train' ? trainSourceNotice() : '';
  return `${notice}${fields.map(key => renderField(sid, key, schema[key], cfg, 'source')).join('')}`;
}

function trainSourceNotice() {
  return '<p class="page-desc">Trainiac 仅限个人非商业使用，无需密钥。服务中断时自动回退到 Huxley2，超过 2 分钟的旧班次会撤下。</p>';
}

function renderWeatherForm(sid, schema, cfg, scope) {
  const mode = cfg.location_mode || 'auto';
  const canLocate = window.isSecureContext && !!navigator.geolocation;
  const locationHint = !canLocate
    ? '当前地址无法获取浏览器位置；可填写城市或经纬度。'
    : (mode === 'auto' ? '自动模式会优先使用经纬度。' : '手动模式会使用城市名。');
  return `
    <fieldset class="location-fields" aria-label="天气位置">
        <div class="field-row">
          ${renderField(sid, 'location_mode', schema.location_mode || {type:'select', options:['auto','manual'], default:'auto'}, cfg, scope)}
          ${renderField(sid, 'city', schema.city || {type:'string', default:''}, cfg, scope)}
        </div>
        <div class="field-row">
          ${renderField(sid, 'latitude', schema.latitude || {type:'string', default:''}, cfg, scope)}
          ${renderField(sid, 'longitude', schema.longitude || {type:'string', default:''}, cfg, scope)}
        </div>
        <div class="btn-row">
          <button class="btn btn-outline btn-sm" data-action="use-current-location" data-scope="${scope}" data-source="${sid}" ${canLocate ? '' : 'disabled title="定位需要 HTTPS 或本机地址"'}><img class="ui-icon" src="/static/icons/locate-fixed.svg" alt="">使用当前位置</button>
          <span class="page-desc">${locationHint}</span>
        </div>
    </fieldset>
    ${renderField(sid, 'api_key', schema.api_key || {type:'string', secret:true, default:''}, cfg, scope)}
    ${renderField(sid, 'units', schema.units || {type:'select', options:['metric','imperial'], default:'metric'}, cfg, scope)}
  `;
}

async function ensureAutoWeatherLocation() {
  const cfg = sources.weather?.config || {};
  if (autoWeatherLocationTried) return;
  if ((cfg.location_mode || 'auto') !== 'auto') return;
  if (cfg.latitude && cfg.longitude) return;
  if (!window.isSecureContext || !navigator.geolocation) return;

  autoWeatherLocationTried = true;
  try {
    const pos = await getBrowserPosition();
    const config = {
      ...cfg,
      location_mode: 'auto',
      latitude: Number(pos.coords.latitude).toFixed(5),
      longitude: Number(pos.coords.longitude).toFixed(5),
      city: '当前位置',
    };
    await saveSource('weather', config, null, '');
    showNotif('已自动使用当前位置天气。', 'success');
    renderPageCards();
    renderSourceList();
  } catch (_) {
    showNotif('浏览器未提供定位；可手动填城市或点击“使用当前位置”。', 'warn');
  }
}

function renderSettings() {
  const activeId = document.activeElement?.id;
  const appSettings = getAppSettings();
  const device = getDeviceSettings();
  setInputValue('brightness', device.brightness ?? 1, activeId);
  setInputValue('overview_rail', appSettings.overview_rail === false ? 'hide' : 'show', activeId);
  setInputValue('language', appSettings.language || 'hybrid', activeId);
  setInputValue('color_theme', appSettings.color_theme || 'amber', activeId);
  const animations = document.getElementById('animations_enabled');
  if (animations && activeId !== 'animations_enabled') animations.checked = appSettings.animations_enabled !== false;
  updateAnimationLabel();
  setInputValue('orientation', device.orientation || 'portrait', activeId);
  updateBrightnessValue();
  document.querySelectorAll('.layout-card').forEach(card => {
    card.classList.toggle('active', card.dataset.layout === getLayout());
    card.setAttribute('aria-pressed', String(card.dataset.layout === getLayout()));
  });
}

function setInputValue(id, value, activeId) {
  const el = document.getElementById(id);
  if (el && activeId !== id) el.value = value;
}

function renderSlots() {
  const el = document.getElementById('slots-container');
  if (!el) return;
  const layout = getSelectedLayout();
  const count = layout === 'dual' ? 2 : (layout === 'carousel' ? 3 : 1);
  const sourceIds = Object.keys(sources);
  el.innerHTML = Array.from({length: count}, (_, i) => {
    const current = getSlots()[i] || sourceIds[0] || 'mock';
    const options = sourceIds.map(sid =>
      `<option value="${esc(sid)}" ${sid === current ? 'selected' : ''}>${esc(slotLabel(sid))}</option>`
    ).join('');
    const label = layout === 'dual' ? (i === 0 ? '左侧 / 上方' : '右侧 / 下方')
      : (layout === 'carousel' ? `轮播槽 ${i + 1}` : '显示页面');
    return `<div class="slot-box"><div class="field"><label for="slot_${i}">${label}</label><select id="slot_${i}">${options}</select></div></div>`;
  }).join('');
}

const RAIL_SOURCE_LABELS = {
  trainiac: 'Trainiac',
  huxley2: 'Huxley2',
  mock: '演示数据',
  transportapi: 'TransportAPI',
};

const RAIL_ERROR_LABELS = {
  NETWORK: '网络异常',
  TIMEOUT: '请求超时',
  'BAD DATA': '数据异常',
  BAD_DATA: '数据异常',
  CONFIG: '配置有误',
  AUTH: '认证失败',
  PARSE: '数据解析失败',
  'RATE LIMIT': '请求过于频繁',
  EMPTY: '暂无车次',
  UNKNOWN: '未知错误',
  ERROR: '服务异常',
};

function railSourceLabel(source) {
  return RAIL_SOURCE_LABELS[source] || '';
}

function railErrorLabel(error) {
  const code = typeof error === 'string' ? error.trim().toUpperCase() : '';
  if (!code) return '';
  if (RAIL_ERROR_LABELS[code]) return RAIL_ERROR_LABELS[code];
  const http = /^HTTP\s+(\d{3})$/.exec(code);
  if (http) {
    const status = http[1];
    if (status === '429') return '请求过多（HTTP 429）';
    if (status.startsWith('5')) return `服务暂不可用（HTTP ${status}）`;
    if (status === '401' || status === '403') return `服务拒绝访问（HTTP ${status}）`;
    return `服务返回异常（HTTP ${status}）`;
  }
  return '服务异常';
}

function railRetryLabel(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return '';
  const sec = Math.max(1, Math.round(value));
  if (sec >= 60) return `冷却剩余约 ${Math.ceil(sec / 60)} 分钟`;
  return `冷却剩余约 ${sec} 秒`;
}

function railHealthDetail(rail, state) {
  if (!rail || typeof rail !== 'object') return '';
  const parts = [];
  const source = railSourceLabel(rail.source);
  const prefix = state === 'ERROR' || state === 'STALE' ? '上次来源' : '来源';
  if (source) parts.push(`${prefix} ${source}${rail.fallback ? '（备用）' : ''}`);
  const error = railErrorLabel(rail.error);
  const backupError = railErrorLabel(rail.fallback_error);
  if (error) parts.push(rail.fallback || backupError ? '主源' + error : error);
  if (backupError) parts.push('备用源' + backupError);
  const retry = railRetryLabel(rail.retry_after);
  if (retry) parts.push(retry);
  return parts.join(' · ');
}

function renderHealth() {
  const labels = {MOCK:'演示', LIVE:'已更新', ERROR:'更新失败', WAIT:'等待更新', STALE:'已过期'};
  const classes = {LIVE:'status-good', ERROR:'status-bad', WAIT:'status-warn', STALE:'status-warn'};
  const rail = deviceStatus.rail;
  const railDetail = railHealthDetail(rail, deviceStatus.sources?.train?.state);
  const entries = Object.entries(deviceStatus.sources || {});
  const list = entries.map(([key, info]) => {
    const stamp = info.updated ? new Date(info.updated * 1000).toLocaleTimeString('zh-CN',
      {hour:'2-digit', minute:'2-digit', hour12:false}) : '';
    const value = labels[info.state] || '未知';
    const time = stamp ? (info.state === 'LIVE' ? ' ' : ' · 上次成功 ') + stamp : '';
    let detail = value + time;
    let klass = classes[info.state] || '';
    if (key === 'train' && railDetail) {
      detail += ` · ${railDetail}`;
      if (rail.fallback && info.state === 'LIVE') klass = 'status-warn';
    }
    return `<span class="${klass}">${esc(slotLabel(key) + ' · ' + detail)}</span>`;
  });
  if (deviceStatus.temp_c > 70) list.unshift('<span class="status-warn">设备温度偏高</span>');
  if (deviceStatus.throttled && deviceStatus.throttled !== '0x0') {
    list.unshift('<span class="status-warn">设备有供电或降频记录，请查看状态</span>');
  }
  for (const id of ['source-health', 'sources-health', 'status-health']) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = list.join('') || '暂无数据源状态';
  }
}

function renderStatus() {
  renderHealth();
  const el = document.getElementById('status-grid');
  if (!el) return;
  const appSettings = getAppSettings();
  const device = getDeviceSettings();
  const temp = deviceStatus.temp_c == null ? '本地不可用' : `${deviceStatus.temp_c}°C`;
  const throttled = deviceStatus.throttled == null ? '本地不可用' : deviceStatus.throttled;
  const updated = deviceStatus.time ? new Date(deviceStatus.time * 1000).toLocaleTimeString('zh-CN', {hour12:false}) : '-';
  const power = appSettings.animations_enabled === false ? '低功耗' : '动画开启';

  el.innerHTML = [
    statusHTML('控制台连接', wsConnected ? '已连接' : '已断开', wsConnected ? 'status-good' : 'status-bad'),
    statusHTML('主机', deviceStatus.hostname || '-', ''),
    statusHTML('设备类型', deviceStatus.is_pi ? 'Raspberry Pi' : 'Mac / 本地预览', ''),
    statusHTML('运行页面', appLabel(getActiveApp()), ''),
    statusHTML('布局 / 槽位', `${layoutLabel(getLayout())} · ${(getSlots().map(slotLabel).join(' / ') || '-')}`, ''),
    statusHTML('功耗模式', power, appSettings.animations_enabled === false ? 'status-good' : 'status-warn'),
    statusHTML('方向', device.orientation === 'portrait' ? '竖屏' : '横屏', ''),
    statusHTML('亮度', `${Math.round((device.brightness ?? 1) * 100)}%`, ''),
    statusHTML('看板语言', appSettings.language === 'en' ? '经典英文' : '中英融合', ''),
    statusHTML('温度', temp, deviceStatus.temp_c && deviceStatus.temp_c > 70 ? 'status-warn' : ''),
    statusHTML('降频状态', throttled === '0x0' ? '正常 · 0x0' : throttled, throttled === '0x0' ? 'status-good' : (throttled === '本地不可用' ? '' : 'status-warn')),
    statusHTML('状态更新时间', updated, ''),
  ].join('');
}

function statusHTML(label, value, klass) {
  return `<div class="status-card"><div class="status-label">${esc(label)}</div><div class="status-value ${klass || ''}">${esc(value)}</div></div>`;
}

function updateAppSwitcher() {
  const current = getActiveApp();
  document.querySelectorAll('.app-switch-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.app === current);
    btn.setAttribute('aria-pressed', String(btn.dataset.app === current));
  });
}

// ---------------------------------------------------------------------------
// Field rendering and collection
// ---------------------------------------------------------------------------

function renderField(sid, key, def, cfg, scope) {
  const keyName = formKey(scope, sid);
  const id = fieldId(scope, sid, key);
  const value = cfg[key] !== undefined ? cfg[key] : (def.default ?? '');
  const label = sid === 'train' && key === 'api_key' ? '密钥（仅 TransportAPI）' : fieldLabel(key, def);

  if (def.type === 'rows') {
    return `
      <div class="field">
        <span class="field-legend">${esc(label)}</span>
        ${renderRowsEditor(scope, sid, value || [])}
        <div class="btn-row" style="margin-top:8px;">
          <button class="btn btn-outline btn-sm" data-action="add-row" data-scope="${scope}" data-source="${sid}">添加一行</button>
        </div>
      </div>`;
  }

  if (def.type === 'multi_select') {
    const current = Array.isArray(value) ? value : (def.default || []);
    const boxes = (def.options || []).map(option => {
      const optValue = optionValue(option);
      return `<label class="check-item">
        <input type="checkbox" name="${id}" value="${esc(optValue)}" data-form-key="${keyName}" ${current.includes(optValue) ? 'checked' : ''}>
        <span>${esc(optionLabel(option))}</span>
      </label>`;
    }).join('');
    return `<div class="field"><span class="field-legend" id="${id}_label">${esc(label)}</span><div class="check-grid" role="group" aria-labelledby="${id}_label">${boxes}</div></div>`;
  }

  if (def.type === 'select') {
    const options = (def.options || []).map(option => {
      const optValue = optionValue(option);
      return `<option value="${esc(optValue)}" ${String(value) === String(optValue) ? 'selected' : ''}>${esc(optionLabel(option))}</option>`;
    }).join('');
    const select = `<select id="${id}" data-form-key="${keyName}">${options}</select>`;
    const field = key.endsWith('_color')
      ? `<div class="color-field"><span class="color-sample" aria-hidden="true" style="background:${colorSample(value)}"></span>${select}</div>`
      : select;
    return `<div class="field"><label for="${id}">${esc(label)}</label>${field}</div>`;
  }

  if (def.secret) {
    const saved = sources[sid]?.secret_fields?.[key] === true;
    return `<div class="field">
      <label for="${id}">${esc(label)}<span id="${id}_saved" ${saved ? '' : 'hidden'}>（已设置，留空保留）</span></label>
      <input type="password" id="${id}" data-form-key="${keyName}" autocomplete="new-password" spellcheck="false">
      <div id="${id}_options" ${saved ? '' : 'hidden'}>
        <label class="toggle-control"><input type="checkbox" id="${id}_clear" data-clear-for="${id}" data-form-key="${keyName}">
          保存时清除${esc(label)}</label>
      </div></div>`;
  }
  const type = def.type === 'number' ? 'number' : 'text';
  return `<div class="field"><label for="${id}">${esc(label)}</label><input type="${type}" id="${id}" data-form-key="${keyName}" value="${esc(String(value))}" placeholder="${esc(String(def.default ?? ''))}"></div>`;
}

function renderRowsEditor(scope, sid, rows) {
  const items = (rows || []).map(row => renderRowItem(row)).join('');
  return `<div class="rows-editor" data-scope="${scope}" data-source="${sid}">${items || '<p class="rows-empty">暂无内容行</p>'}</div>`;
}

function renderRowItem(row) {
  const left = typeof row === 'string' ? row : (row.left || '');
  const right = typeof row === 'string' ? '' : (row.right || '');
  return `
    <div class="row-editor-item">
      <input type="text" class="row-left" value="${esc(left)}" placeholder="左侧文字" aria-label="左侧文字">
      <input type="text" class="row-right" value="${esc(right)}" placeholder="右侧" aria-label="右侧文字">
      <button class="btn btn-ghost del" data-action="delete-row" aria-label="删除此行" title="删除此行">×</button>
    </div>`;
}

function addRow(scope, sid) {
  const editor = document.querySelector(`.rows-editor[data-scope="${scope}"][data-source="${sid}"]`);
  if (!editor) return;
  editor.querySelector('.rows-empty')?.remove();
  editor.insertAdjacentHTML('beforeend', renderRowItem({left: '', right: ''}));
  editor.lastElementChild?.querySelector('input')?.focus();
  dirtyForms.add(formKey(scope, sid));
}

function fieldId(scope, sid, key) {
  return `field_${scope}_${sid}_${key}`;
}

function collectSourceConfig(sid, scope) {
  const schema = sources[sid]?.schema || {};
  const config = {};
  Object.entries(schema).forEach(([key, def]) => {
    const id = fieldId(scope, sid, key);
    if (def.type === 'rows') {
      const editor = document.querySelector(`.rows-editor[data-scope="${scope}"][data-source="${sid}"]`);
      if (editor) config[key] = collectRows(editor);
      return;
    }
    if (def.type === 'multi_select') {
      const boxes = Array.from(document.querySelectorAll(`input[name="${id}"]:checked`));
      if (boxes.length || document.querySelector(`input[name="${id}"]`)) {
        config[key] = boxes.map(box => box.value);
      }
      return;
    }
    const el = document.getElementById(id);
    if (!el) return;
    if (def.secret) {
      if (document.getElementById(`${id}_clear`)?.checked) config[key] = '';
      else if (el.value.trim()) config[key] = el.value.trim();
      return;
    }
    config[key] = def.type === 'number' ? Number(el.value) : el.value;
  });
  return config;
}

function collectRows(editor) {
  return Array.from(editor.querySelectorAll('.row-editor-item')).map(item => ({
    left: item.querySelector('.row-left')?.value || '',
    right: item.querySelector('.row-right')?.value || '',
  }));
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

function isCurrentPage(card) {
  if (getActiveApp() !== 'uk_station') return false;
  const slots = getSlots();
  if (card.id === 'overview') {
    return getLayout() === 'single' && slots[0] === 'mock' && (sources.mock?.config?.preset || 'overview') === 'overview';
  }
  return getLayout() === 'single' && slots[0] === card.source;
}

async function savePage(cardId) {
  const card = PAGE_CARDS.find(item => item.id === cardId);
  if (!card) return;
  const config = collectSourceConfig(card.source, 'page');
  await saveSource(card.source, config, formKey('page', card.source), `${card.title}已保存并刷新`);
}

async function setCurrentPage(cardId) {
  const card = PAGE_CARDS.find(item => item.id === cardId);
  if (!card) return;
  // Switch using the saved configuration. Never submit an editor draft here.
  if (card.preset && sources.mock?.config?.preset !== card.preset) {
    await saveSource('mock', {preset: card.preset}, null, '');
  }
  await ensureStationApp();
  await apiRequest('/api/app/uk_station/layout', {
    method: 'POST',
    body: {layout: 'single', slots: [card.id === 'overview' ? 'mock' : card.source]},
  });
  updateLocalLayout('single', [card.id === 'overview' ? 'mock' : card.source]);
  applyStateToUI();
  document.querySelector(`[data-card="${card.id}"] .edit-page`)?.focus({preventScroll: true});
  showNotif(`已切换到${card.title}`, 'success');
}

async function saveCycle(enable) {
  const config = collectSourceConfig('mock', 'cycle');
  if (enable) config.preset = 'cycle';
  await saveSource('mock', config, formKey('cycle', 'mock'), enable ? '' : '轮播设置已保存');
  if (enable) {
    await ensureStationApp();
    await apiRequest('/api/app/uk_station/layout', {
      method: 'POST',
      body: {layout: 'single', slots: ['mock']},
    });
    updateLocalLayout('single', ['mock']);
    renderAll();
    showNotif('低功耗轮播已启用', 'success');
  }
}

async function saveSourceFromForm(sid, scope) {
  const config = collectSourceConfig(sid, scope);
  await saveSource(sid, config, formKey(scope, sid), `${sourceTitle(sid)}已保存并刷新`);
}

async function saveSource(sid, config, dirtyKey, successText) {
  let refreshWarning = '';
  try {
    const result = await apiRequest(`/api/source/${sid}/config?wait=1`, {method: 'POST', body: config});
    if (result?.warning) refreshWarning = result.warning;
  } catch (err) {
    if (!err?.data?.saved) throw err;
    refreshWarning = err.message || '刷新失败，请稍后重试。';
  } finally {
    await loadDeviceStatus();
  }
  sources[sid] = sources[sid] || {};
  const info = sources[sid];
  info.config = {...(info.config || {})};
  for (const [key, value] of Object.entries(config)) {
    if (!info.schema?.[key]?.secret) info.config[key] = value;
    else (info.secret_fields ??= {})[key] = Boolean(value);
  }
  let notice = refreshWarning ? `配置已保存；${refreshWarning}` : successText;
  let noticeType = refreshWarning ? 'warn' : 'success';
  if (dirtyKey) {
    // A slow refresh can finish after the user has resumed typing.
    const scope = dirtyKey.split(':')[0];
    const current = collectSourceConfig(sid, scope);
    const fields = new Set([...Object.keys(current), ...Object.keys(info.secret_fields || {})]);
    const unchanged = [...fields].every(key =>
      JSON.stringify(current[key]) === JSON.stringify(config[key]));
    // Erase the submitted credential, not a newer edit made while waiting.
    for (const [key, saved] of Object.entries(info.secret_fields || {})) {
      if (!(key in config) || current[key] !== config[key]) continue;
      const id = fieldId(scope, sid, key);
      const input = document.getElementById(id);
      if (!input) continue;
      input.value = '';
      input.disabled = false;
      document.getElementById(`${id}_clear`).checked = false;
      document.getElementById(`${id}_saved`).hidden = !saved;
      document.getElementById(`${id}_options`).hidden = !saved;
    }
    if (unchanged) dirtyForms.delete(dirtyKey);
    else {
      notice = refreshWarning
        ? '已保存上一版，但刷新失败；后续修改尚未保存。'
        : '已保存上一版，后续修改尚未保存。';
      noticeType = refreshWarning ? 'warn' : 'success';
    }
  }
  // The same source is editable from several views. Sync only clean peers.
  if (dirtyKey !== formKey('source', sid)) renderSourceList();
  if (dirtyKey !== formKey('page', sid)) renderPageCards();
  if (sid === 'mock' && dirtyKey !== formKey('cycle', sid)) renderCyclePanel();
  renderDisplaySummary();
  renderStatus();
  updatePageSelection();
  updateDrafts();
  if (notice) showNotif(notice, noticeType);
}

async function refreshSource(sid) {
  try {
    await apiRequest(`/api/source/${sid}/refresh?wait=1`, {method: 'POST'});
  } finally {
    await loadDeviceStatus();
  }
  showNotif(`${sourceTitle(sid)}已刷新`, 'success');
}

async function useCurrentLocation(scope, sid) {
  if (!window.isSecureContext || !navigator.geolocation) {
    throw new Error('浏览器定位需要 HTTPS 或本机地址；请改用手动城市。');
  }
  const pos = await getBrowserPosition();
  setWeatherLocationFields(scope, sid, pos.coords.latitude, pos.coords.longitude);
  dirtyForms.add(formKey(scope, sid));
  updateDrafts();
  showNotif('已填入当前位置，请保存并刷新。', 'success');
}

function getBrowserPosition() {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, {
      enableHighAccuracy: false,
      timeout: 10000,
      maximumAge: 600000,
    });
  });
}

function setWeatherLocationFields(scope, sid, lat, lon) {
  const latEl = document.getElementById(fieldId(scope, sid, 'latitude'));
  const lonEl = document.getElementById(fieldId(scope, sid, 'longitude'));
  const cityEl = document.getElementById(fieldId(scope, sid, 'city'));
  const modeEl = document.getElementById(fieldId(scope, sid, 'location_mode'));
  if (latEl) latEl.value = Number(lat).toFixed(5);
  if (lonEl) lonEl.value = Number(lon).toFixed(5);
  if (cityEl) cityEl.value = '当前位置';
  if (modeEl) modeEl.value = 'auto';
}

async function ensureStationApp() {
  if (getActiveApp() === 'uk_station') return;
  await apiRequest('/api/current-app', {method: 'POST', body: {app_id: 'uk_station'}});
  state.current_app = 'uk_station';
}

async function switchApp(appId) {
  const data = await apiRequest('/api/current-app', {method: 'POST', body: {app_id: appId}});
  state.current_app = data.current_app || appId;
  updateAppSwitcher();
  renderStatus();
  renderDisplaySummary();
  updatePageSelection();
  showNotif(`已切换到${appLabel(getActiveApp())}`, 'success');
}

async function applyLayout() {
  const layout = getSelectedLayout();
  const count = layout === 'dual' ? 2 : (layout === 'carousel' ? 3 : 1);
  const slots = Array.from({length: count}, (_, i) => document.getElementById(`slot_${i}`)?.value || 'mock');
  await ensureStationApp();
  await apiRequest('/api/app/uk_station/layout', {method: 'POST', body: {layout, slots}});
  updateLocalLayout(layout, slots);
  renderAll();
  showNotif('布局已应用', 'success');
}

function updateLocalLayout(layout, slots) {
  state.apps = state.apps || {};
  state.apps.uk_station = state.apps.uk_station || {};
  state.apps.uk_station.layout = layout;
  state.apps.uk_station.slots = slots;
}

function getSelectedLayout() {
  return document.querySelector('.layout-card.active')?.dataset.layout || getLayout();
}

function scheduleSettings() {
  clearTimeout(settingsTimer);
  settingsTimer = setTimeout(pushSettings, 650);
}

async function pushSettings() {
  const orientationChanged = getDeviceSettings().orientation !== document.getElementById('orientation')?.value;
  const appSettings = {
    overview_rail: document.getElementById('overview_rail')?.value !== 'hide',
    language: document.getElementById('language')?.value || 'hybrid',
    color_theme: document.getElementById('color_theme')?.value || 'amber',
    animations_enabled: document.getElementById('animations_enabled')?.checked === true,
  };
  const deviceSettings = {
    brightness: Number(document.getElementById('brightness')?.value || 1),
    orientation: document.getElementById('orientation')?.value || 'portrait',
  };
  try {
    await Promise.all([
      apiRequest('/api/app/uk_station/settings', {method: 'POST', body: appSettings}),
      apiRequest('/api/device-settings', {method: 'POST', body: deviceSettings}),
    ]);
    state.apps = state.apps || {};
    state.apps.uk_station = state.apps.uk_station || {};
    state.apps.uk_station.app_settings = {...(state.apps.uk_station.app_settings || {}), ...appSettings};
    state.device_settings = {...(state.device_settings || {}), ...deviceSettings};
    renderDisplaySummary();
    updatePageSelection();
    renderStatus();
    showNotif(orientationChanged ? '显示设置已保存，方向重启后生效' : '显示设置已保存', 'success');
  } catch (err) {
    showNotif(err.message || '显示设置保存失败', 'error');
  }
}

// ---------------------------------------------------------------------------
// DOM events
// ---------------------------------------------------------------------------

document.addEventListener('click', evt => {
  const nav = evt.target.closest('.nav-item[data-page]');
  if (nav) {
    navigate(nav.dataset.page);
    return;
  }

  const layoutCard = evt.target.closest('.layout-card[data-layout]');
  if (layoutCard) {
    document.querySelectorAll('.layout-card').forEach(card => {
      card.classList.remove('active');
      card.setAttribute('aria-pressed', 'false');
    });
    layoutCard.classList.add('active');
    layoutCard.setAttribute('aria-pressed', 'true');
    renderSlots();
    return;
  }

  const button = evt.target.closest('[data-action]');
  if (!button) return;
  const action = button.dataset.action;

  if (action === 'toggle-page' || action === 'toggle-cycle') {
    const panel = document.getElementById(button.getAttribute('aria-controls'));
    panel.hidden = !panel.hidden;
    button.setAttribute('aria-expanded', String(!panel.hidden));
    if (action === 'toggle-page') {
      const id = button.dataset.pageCard;
      if (panel.hidden) openPages.delete(id);
      else openPages.add(id);
    }
    if (!panel.hidden) button.scrollIntoView({block: 'nearest'});
    return;
  }

  if (action === 'toggle-source') {
    const sid = button.dataset.source;
    if (openSources.has(sid)) openSources.delete(sid);
    else openSources.add(sid);
    button.closest('.source-card')?.classList.toggle('open');
    button.setAttribute('aria-expanded', String(openSources.has(sid)));
    return;
  }

  if (action === 'add-row') {
    addRow(button.dataset.scope, button.dataset.source);
    updateDrafts();
    return;
  }

  if (action === 'delete-row') {
    const item = button.closest('.row-editor-item');
    const editor = button.closest('.rows-editor');
    if (editor) dirtyForms.add(formKey(editor.dataset.scope, editor.dataset.source));
    item?.remove();
    if (editor && !editor.children.length) editor.innerHTML = '<p class="rows-empty">暂无内容行</p>';
    updateDrafts();
    return;
  }

  const runners = {
    'retry-load': () => location.reload(),
    'refresh-all': () => Promise.all([loadDeviceStatus(), loadSources(true)]),
    'reload-sources': () => Promise.all([loadSources(true), loadDeviceStatus()]),
    'refresh-device-status': () => loadDeviceStatus(),
    'save-cycle': () => saveCycle(false),
    'enable-cycle': () => saveCycle(true),
    'set-current-page': () => setCurrentPage(button.dataset.pageCard),
    'save-page': () => savePage(button.dataset.pageCard),
    'save-source': () => saveSourceFromForm(button.dataset.source, 'source'),
    'refresh-source': () => refreshSource(button.dataset.source),
    'use-current-location': () => useCurrentLocation(button.dataset.scope, button.dataset.source),
    'switch-app': () => switchApp(button.dataset.app),
    'apply-layout': () => applyLayout(),
  };
  if (runners[action]) {
    runButtonAction(button, '处理中...', runners[action]);
  }
});

document.addEventListener('input', evt => {
  markDirtyFromElement(evt.target);
  maybeSwitchWeatherToManual(evt.target);
  if (evt.target.closest('.rows-editor')) {
    const editor = evt.target.closest('.rows-editor');
    dirtyForms.add(formKey(editor.dataset.scope, editor.dataset.source));
  }
  if (evt.target.closest('.page-card')) updateDrafts();
  if (evt.target.id === 'brightness') scheduleSettings();
  if (evt.target.id === 'brightness') updateBrightnessValue();
});

function maybeSwitchWeatherToManual(target) {
  if (!target?.id || !target.id.endsWith('_weather_city')) return;
  if (!target.value.trim() || target.value.trim() === '当前位置') return;
  const parts = target.id.split('_');
  const scope = parts[1];
  const modeEl = document.getElementById(fieldId(scope, 'weather', 'location_mode'));
  if (modeEl && modeEl.value === 'auto') {
    modeEl.value = 'manual';
    dirtyForms.add(formKey(scope, 'weather'));
  }
}

document.addEventListener('change', evt => {
  markDirtyFromElement(evt.target);
  const clearFor = evt.target.dataset.clearFor;
  if (clearFor) document.getElementById(clearFor).disabled = evt.target.checked;
  const swatch = evt.target.closest('.color-field')?.querySelector('.color-sample');
  if (swatch) swatch.style.background = colorSample(evt.target.value);
  if (['overview_rail', 'language', 'color_theme', 'animations_enabled', 'orientation'].includes(evt.target.id)) {
    updateAnimationLabel();
    scheduleSettings();
  }
});

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------

function orderedFields(sid, schema) {
  const preferred = {
    train: ['station_crs', 'destination_crs', 'data_source', 'huxley2_base_url', 'api_key'],
    custom: ['title', 'title_color', 'subtitle', 'rows', 'header_left', 'header_right',
             'status_text', 'status_color', 'footer', 'ticker'],
    calendar: ['ical_url', 'lookahead_days'],
  }[sid] || [];
  return [...preferred.filter(key => key in schema), ...Object.keys(schema).filter(key => !preferred.includes(key))];
}

function appLabel(appId) {
  return {uk_station: '展示看板', system_status: '系统状态'}[appId] || appId;
}

function colorSample(value) {
  return {amber: '#ff9500', green: '#50dc50', white: '#dcdcdc', orange: '#ffa01e', red: '#dc3232'}[value] || '#ff9500';
}

function updateBrightnessValue() {
  const slider = document.getElementById('brightness');
  const output = document.getElementById('brightness-value');
  if (slider && output) output.textContent = `${Math.round(Number(slider.value) * 100)}%`;
}

function updateAnimationLabel() {
  const input = document.getElementById('animations_enabled');
  const label = document.getElementById('animation-state');
  if (input && label) label.textContent = input.checked ? '开启连续动画' : '关闭（低功耗）';
}

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

bootstrap();
