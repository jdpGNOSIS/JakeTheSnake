/* ============================================================
   SNAKE_BOTNET — Main Application Controller
   Panel nav, farm/follow/nest ops, armory, pool, themes
   ============================================================ */

/* ===== STATE ===== */
let currentStep = 'welcome';
let farmJobId = null;
let followJobId = null;
let nestPollTimer = null;
let nestStartTime = null;
let serverUpSince = Date.now();
let currentTheme = 'matrix';

/* ===== THEME SYSTEM ===== */
const THEMES = ['matrix', 'cyberpunk', 'amber', 'blood', 'ice'];
const THEME_LABELS = ['MATRIX', 'CYBERPUNK', 'AMBER', 'BLOOD RED', 'ICE'];

function setTheme(name) {
  if (!THEMES.includes(name)) return;
  currentTheme = name;
  document.body.className = `theme-${name}`;
  localStorage.setItem('jts-theme', name);
  /* Refresh 3D background colors */
  if (window.particleBG && window.particleBG.refreshTheme) {
    window.particleBG.refreshTheme();
  }
  /* Update swatches */
  document.querySelectorAll('.theme-swatch').forEach(s => {
    s.classList.toggle('active', s.dataset.theme === name);
  });
  window.notify?.info('Theme', THEME_LABELS[THEMES.indexOf(name)]);
}

function cycleTheme() {
  const idx = THEMES.indexOf(currentTheme);
  setTheme(THEMES[(idx + 1) % THEMES.length]);
}

/* Load saved theme */
(function() {
  const saved = localStorage.getItem('jts-theme');
  if (saved && THEMES.includes(saved)) {
    currentTheme = saved;
    document.body.className = `theme-${saved}`;
  }
})();

/* ===== NAVIGATION ===== */
function goStep(step) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.wiz-step').forEach(w => w.classList.remove('active'));
  const panel = document.getElementById('panel-' + step);
  if (panel) panel.classList.add('active');
  const wizEl = document.querySelector(`.wiz-step[data-step="${step}"]`);
  if (wizEl) wizEl.classList.add('active');
  currentStep = step;
  const footer = document.getElementById('footerStep');
  if (footer) footer.textContent = step.toUpperCase();

  /* Auto-actions per step */
  if (step === 'system') runSystemCheck();
  if (step === 'proxies') checkProxies();
  if (step === 'farm') loadPoolStatus('farmPoolStatus');
  if (step === 'follow') { loadPoolStatus('followPoolStatus'); updateTargetCount(); }
  if (step === 'nest') { loadArmory(); if (!nestPollTimer) pollNest(); }
  if (step === 'viewer') loadMiniViewer();
  if (step === 'advanced') showTab('slither');

  window.palette?.close();
}

function showTab(tab) {
  document.querySelectorAll('.sub-panel').forEach(p => p.style.display = 'none');
  const el = document.getElementById('sub-' + tab);
  if (el) el.style.display = 'block';
  if (tab === 'history') loadHistory();
  if (tab === 'emails') loadEmails();
  if (tab === 'pool') loadPool();
  if (tab === 'proxies2') loadProxyStats2();
}

/* ===== SYSTEM CHECK ===== */
async function runSystemCheck() {
  const ids = ['sysBrowser', 'sysProxies', 'sysWarp', 'sysPool'];
  ids.forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.className = 'status-cell neutral';
      const val = el.querySelector('.val');
      if (val) val.textContent = '...';
    }
  });

  const nextBtn = document.getElementById('sysNext');
  const issues = document.getElementById('sysIssues');
  const actions = document.getElementById('sysActions');
  if (nextBtn) nextBtn.style.display = 'none';
  if (issues) issues.style.display = 'none';
  if (actions) actions.innerHTML = '<button class="btn btn-info" disabled>⟳ SCANNING...</button>';

  try {
    const r = await fetch('/api/guide');
    const data = await r.json();

    const setCell = (id, val, cls) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.querySelector('.val').textContent = val;
      el.className = 'status-cell ' + cls;
    };

    setCell('sysBrowser', data.browser_ready ? 'ON' : 'OFF', data.browser_ready ? 'good' : 'bad');
    setCell('sysProxies', data.proxies_ready ? `OK (${data.proxy_count || '?'})` : 'NONE', data.proxies_ready ? 'good' : 'bad');
    setCell('sysWarp', data.warp_active ? 'WARP' : (data.tor_active ? 'TOR' : 'OFF'), data.warp_active || data.tor_active ? 'good' : 'warn');
    setCell('sysPool', (data.pool_count || 0) > 0 ? data.pool_count : 'EMPTY', (data.pool_count || 0) > 0 ? 'good' : 'warn');

    updateStatusBar(data);

    if (issues) {
      issues.style.display = 'block';
      if (data.issues && data.issues.length) {
        issues.className = 'result-box warning';
        issues.textContent = '⚠ ' + data.issues.join('\n⚠ ');
      } else {
        issues.className = 'result-box success';
        issues.textContent = '✓ ALL SYSTEMS NOMINAL';
      }
    }

    if (nextBtn) nextBtn.style.display = 'block';
    if (actions) actions.innerHTML = '<button class="btn btn-info" onclick="runSystemCheck()">⟳ RESCAN</button>';
  } catch (e) {
    if (issues) {
      issues.style.display = 'block';
      issues.className = 'result-box error';
      issues.textContent = '⨯ SCAN FAILED: ' + e.message;
    }
    if (actions) actions.innerHTML = '<button class="btn btn-danger" onclick="runSystemCheck()">⟳ RETRY</button>';
    window.term?.error('System check failed: ' + e.message);
  }
}

/* ===== STATUS BAR ===== */
async function updateStatusBar(data) {
  const set = (id, val, cls) => {
    const el = document.getElementById(id);
    if (el) {
      el.querySelector('.sb-val').textContent = val;
      el.className = 'sb-item ' + cls;
    }
  };

  set('sbBrowser', data.browser_ready ? 'RUNNING' : 'OFF', data.browser_ready ? 'online' : 'offline');
  set('sbProxies', data.proxies_ready ? (data.proxy_count || 'OK') : 'NONE', data.proxies_ready ? 'online' : 'offline');
  set('sbWarp', data.warp_active ? 'WARP' : (data.tor_active ? 'TOR' : 'OFF'), data.warp_active || data.tor_active ? 'online' : 'warning');
  set('sbPool', data.pool_count || 0, data.pool_count > 0 ? 'online' : 'warning');
}

/* Uptime ticker */
setInterval(() => {
  const el = document.getElementById('sbUptime');
  if (el) {
    const uptime = Math.floor((Date.now() - serverUpSince) / 1000);
    const h = String(Math.floor(uptime / 3600)).padStart(2, '0');
    const m = String(Math.floor((uptime % 3600) / 60)).padStart(2, '0');
    const s = String(uptime % 60).padStart(2, '0');
    el.querySelector('.sb-val').textContent = `${h}:${m}:${s}`;
  }
}, 1000);

/* ===== PROXY ===== */
async function checkProxies() {
  try {
    const r = await fetch('/api/proxy');
    const d = await r.json();
    const ps = document.getElementById('proxyStatus');
    if (ps) {
      const alive = d.alive || 0;
      ps.querySelector('.val').textContent = alive >= 3 ? alive : (alive > 0 ? alive : '0');
      ps.className = 'status-cell ' + (alive >= 3 ? 'good' : (alive > 0 ? 'warn' : 'bad'));
    }

    const gr = await fetch('/api/guide');
    const gd = await gr.json();
    const ws = document.getElementById('warpStatus');
    if (ws) {
      ws.querySelector('.val').textContent = gd.warp_active ? 'WARP' : (gd.tor_active ? 'TOR' : 'OFF');
      ws.className = 'status-cell ' + (gd.warp_active || gd.tor_active ? 'good' : 'warn');
    }
    updateStatusBar(gd);
  } catch (e) { /* silent */ }
}

async function addProxy() {
  const val = document.getElementById('proxyInput')?.value.trim();
  if (!val) return;
  try {
    await fetch('/api/proxy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ proxy: val })
    });
    document.getElementById('proxyInput').value = '';
    const box = document.getElementById('proxyResult');
    if (box) {
      box.style.display = 'block';
      box.className = 'result-box success';
      box.textContent = '> PROXY INJECTED: ' + val;
    }
    window.notify?.success('Proxy', `Injected ${val}`);
    checkProxies();
  } catch (e) {
    const box = document.getElementById('proxyResult');
    if (box) {
      box.style.display = 'block';
      box.className = 'result-box error';
      box.textContent = '> ERROR: ' + e.message;
    }
  }
}

async function scrapeProxies() {
  const box = document.getElementById('proxyResult');
  if (box) {
    box.style.display = 'block';
    box.className = 'result-box info';
    box.textContent = '> SCRAPING 20+ PROXY SOURCES...';
  }
  window.notify?.info('Proxy', 'Scraping free proxy sources...');
  try {
    const r = await fetch('/api/proxy/scrape', { method: 'POST' });
    const d = await r.json();
    if (box) {
      box.className = 'result-box success';
      box.textContent = d.message || '> SCRAPE COMPLETE';
    }
    window.notify?.success('Proxy', d.message || 'Scrape complete');
    setTimeout(checkProxies, 5000);
  } catch (e) {
    if (box) {
      box.className = 'result-box error';
      box.textContent = '> ERROR: ' + e.message;
    }
  }
}

async function validateProxies() {
  const box = document.getElementById('proxyResult');
  if (box) {
    box.style.display = 'block';
    box.className = 'result-box info';
    box.textContent = '> VALIDATING PROXY CHAIN...';
  }
  window.notify?.info('Proxy', 'Validating all proxies...');
  await fetch('/api/proxy', { method: 'PUT' });
  setTimeout(async () => {
    if (box) {
      box.className = 'result-box success';
      box.textContent = '> VALIDATION COMPLETE';
    }
    window.notify?.success('Proxy', 'Validation complete');
    checkProxies();
  }, 5000);
}

/* ===== FARM ===== */
let farmPollTimer = null;

async function startFarm() {
  const btn = document.getElementById('btnFarm');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '⟳ DEPLOYING...';
  }

  const platform = document.getElementById('farmPlatform')?.value || 'instagram';
  const count = parseInt(document.getElementById('farmCount')?.value, 10) || 3;

  const box = document.getElementById('farmResult');
  if (box) {
    box.style.display = 'block';
    box.className = 'result-box info';
    box.textContent = `> DEPLOYING ${count} AGENTS [${platform.toUpperCase()}]`;
  }

  try {
    const r = await fetch('/api/farm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ platform, count })
    });
    const data = await r.json();
    if (data.error) {
      if (box) { box.className = 'result-box error'; box.textContent = '> ERROR: ' + data.error; }
      if (btn) { btn.disabled = false; btn.textContent = 'DEPLOY FARM'; }
      window.notify?.error('Farm', data.error);
      return;
    }
    farmJobId = data.job_id;
    if (box) box.textContent = `> JOB ${data.job_id} DEPLOYED\n> EACH AGENT: ~5-15 MIN`;
    const fill = document.getElementById('farmProgressFill');
    const text = document.getElementById('farmProgressText');
    if (fill) fill.style.width = '10%';
    if (text) text.textContent = 'AGENTS BOOTING...';
    farmPollTimer = setInterval(pollFarm, 5000);
    window.notify?.success('Farm', `Job ${data.job_id}: ${count} agents deploying`);
  } catch (e) {
    if (box) { box.className = 'result-box error'; box.textContent = '> ERROR: ' + e.message; }
    if (btn) { btn.disabled = false; btn.textContent = 'DEPLOY FARM'; }
  }
}

async function pollFarm() {
  if (!farmJobId) return;
  try {
    const r = await fetch('/api/status/' + farmJobId);
    const data = await r.json();
    if (data.error) return;

    if (data.status === 'completed') {
      clearInterval(farmPollTimer);
      farmPollTimer = null;
      const box = document.getElementById('farmResult');
      if (box) { box.className = 'result-box success'; box.textContent = '> FARM COMPLETE'; }
      const fill = document.getElementById('farmProgressFill');
      const text = document.getElementById('farmProgressText');
      if (fill) fill.style.width = '100%';
      if (text) text.textContent = '100% // DONE';
      const btn = document.getElementById('btnFarm');
      if (btn) { btn.disabled = false; btn.textContent = 'DEPLOY MORE'; }
      loadPoolStatus('farmPoolStatus');
      const gr = await fetch('/api/guide');
      updateStatusBar(await gr.json());
      window.notify?.success('Farm', 'All agents completed');
    } else if (data.status === 'failed') {
      clearInterval(farmPollTimer);
      farmPollTimer = null;
      const box = document.getElementById('farmResult');
      if (box) { box.className = 'result-box error'; box.textContent = '> FARM FAILED: ' + (data.error || 'UNKNOWN'); }
      const btn = document.getElementById('btnFarm');
      if (btn) { btn.disabled = false; btn.textContent = 'RETRY'; }
      window.notify?.error('Farm', data.error || 'Job failed');
    } else {
      const fill = document.getElementById('farmProgressFill');
      const text = document.getElementById('farmProgressText');
      if (fill) fill.style.width = '30%';
      if (text) text.textContent = `AGENTS ACTIVE // ${data.done || 0}/${data.total || '?'}`;
      loadPoolStatus('farmPoolStatus');
    }
  } catch (e) { /* silent */ }
}

async function loadPoolStatus(elId) {
  try {
    const r = await fetch('/api/pool/stats');
    const d = await r.json();
    const el = document.getElementById(elId);
    if (el) {
      const total = (d.active || 0) + (d.fresh || 0);
      el.querySelector('.val').textContent = total;
      el.className = 'status-cell ' + (total > 0 ? 'good' : 'neutral');
    }
  } catch (e) { /* silent */ }
}

function updateTargetCount() {
  const val = document.getElementById('followTargets')?.value.trim() || '';
  const targets = val.split(',').filter(t => t.trim());
  const el = document.getElementById('followTargetCount');
  if (el) el.querySelector('.val').textContent = targets.length;
}

document.addEventListener('DOMContentLoaded', () => {
  const el = document.getElementById('followTargets');
  if (el) el.addEventListener('input', updateTargetCount);
});

/* ===== FOLLOW / STRIKE ===== */
let followPollTimer = null;

async function startFollow() {
  const btn = document.getElementById('btnFollow');
  if (btn) { btn.disabled = true; btn.textContent = '⟳ STRIKING...'; }

  const platform = document.getElementById('followPlatform')?.value || 'instagram';
  const raw = document.getElementById('followTargets')?.value.trim() || '';
  const targets = raw.split(',').map(t => t.trim()).filter(t => t);
  const farmCount = parseInt(document.getElementById('followFarmCount')?.value, 10) || 2;

  if (!targets.length) {
    const box = document.getElementById('followResult');
    if (box) { box.style.display = 'block'; box.className = 'result-box error'; box.textContent = '> NO TARGETS SPECIFIED'; }
    if (btn) { btn.disabled = false; btn.textContent = 'EXECUTE STRIKE'; }
    return;
  }

  const box = document.getElementById('followResult');
  if (box) { box.style.display = 'block'; box.className = 'result-box info'; box.textContent = `> STRIKE: ${targets.length} TARGETS`; }

  try {
    const r = await fetch('/api/api-follow', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ platform, targets, farm_count: farmCount })
    });
    const data = await r.json();
    if (data.error) {
      if (box) { box.className = 'result-box error'; box.textContent = '> ERROR: ' + data.error; }
      if (btn) { btn.disabled = false; btn.textContent = 'EXECUTE STRIKE'; }
      window.notify?.error('Strike', data.error);
      return;
    }
    followJobId = data.job_id;
    if (box) box.textContent = `> STRIKE ${data.job_id} LAUNCHED\n> TARGETS: ${targets.length}`;
    const fill = document.getElementById('followProgressFill');
    const text = document.getElementById('followProgressText');
    if (fill) fill.style.width = '5%';
    if (text) text.textContent = 'STRIKE IN PROGRESS...';
    followPollTimer = setInterval(pollFollow, 3000);
    window.notify?.success('Strike', `Job ${data.job_id} launched against ${targets.length} targets`);
  } catch (e) {
    if (box) { box.className = 'result-box error'; box.textContent = '> ERROR: ' + e.message; }
    if (btn) { btn.disabled = false; btn.textContent = 'EXECUTE STRIKE'; }
  }
}

async function pollFollow() {
  if (!followJobId) return;
  try {
    const r = await fetch('/api/status/' + followJobId);
    const data = await r.json();
    if (data.error) return;

    if (data.status === 'completed') {
      clearInterval(followPollTimer);
      followPollTimer = null;
      const result = data.result || {};
      const box = document.getElementById('followResult');
      if (box) { box.className = 'result-box success'; box.textContent = `> STRIKE COMPLETE: ${result.successes || 0}/${result.total || 0} HITS`; }
      const fill = document.getElementById('followProgressFill');
      const text = document.getElementById('followProgressText');
      if (fill) fill.style.width = '100%';
      if (text) text.textContent = '100% // STRIKE COMPLETE';
      const btn = document.getElementById('btnFollow');
      if (btn) { btn.disabled = false; btn.textContent = 'STRIKE AGAIN'; }
      loadPoolStatus('followPoolStatus');
      const gr = await fetch('/api/guide');
      updateStatusBar(await gr.json());
      window.notify?.success('Strike', `Complete: ${result.successes || 0}/${result.total || 0} hits`);
    } else if (data.status === 'failed') {
      clearInterval(followPollTimer);
      followPollTimer = null;
      const box = document.getElementById('followResult');
      if (box) { box.className = 'result-box error'; box.textContent = '> STRIKE FAILED: ' + (data.error || 'UNKNOWN'); }
      const btn = document.getElementById('btnFollow');
      if (btn) { btn.disabled = false; btn.textContent = 'RETRY'; }
      window.notify?.error('Strike', data.error || 'Job failed');
    } else if (data.status === 'running') {
      const total = Math.max(data.total || 1, 1);
      const pct = Math.min(90, ((data.done || 0) / total) * 100);
      const fill = document.getElementById('followProgressFill');
      const text = document.getElementById('followProgressText');
      const box = document.getElementById('followResult');
      if (fill) fill.style.width = pct + '%';
      if (text) text.textContent = `${data.done || 0}/${data.total || '?'} HITS`;
      if (box) box.textContent = `> STRIKE ACTIVE: ${data.done || 0}/${data.total || '?'}`;
    }
  } catch (e) { /* silent */ }
}

/* ===== NEST ===== */
async function nestStart() {
  const platform = document.getElementById('nestPlatform')?.value || 'instagram';
  const pace = parseInt(document.getElementById('nestPace')?.value, 10) || 3;
  const maxAcc = parseInt(document.getElementById('nestMax')?.value, 10) || 0;

  try {
    const r = await fetch('/api/nest/produce', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ platform, pace, max_accounts: maxAcc })
    });
    const d = await r.json();
    if (d.error) {
      window.notify?.error('Nest', d.error);
      return;
    }
    const startBtn = document.getElementById('btnNestStart');
    const stopBtn = document.getElementById('btnNestStop');
    const status = document.getElementById('nestStatus');
    if (startBtn) startBtn.style.display = 'none';
    if (stopBtn) stopBtn.style.display = 'inline-flex';
    if (status) status.style.display = 'block';
    nestStartTime = Date.now();
    if (!nestPollTimer) pollNest();
    window.notify?.success('Nest', `Production booted: ${pace} acc/hr`);
  } catch (e) {
    window.notify?.error('Nest', e.message);
  }
}

async function nestStop() {
  try {
    await fetch('/api/nest/halt', { method: 'POST' });
    const startBtn = document.getElementById('btnNestStart');
    const stopBtn = document.getElementById('btnNestStop');
    const status = document.getElementById('nestStatus');
    if (startBtn) startBtn.style.display = 'inline-flex';
    if (stopBtn) stopBtn.style.display = 'none';
    if (status) status.style.display = 'none';
    if (nestPollTimer) { clearInterval(nestPollTimer); nestPollTimer = null; }
    window.notify?.warning('Nest', 'Production halted');
  } catch (e) { /* silent */ }
}

async function pollNest() {
  try {
    const r = await fetch('/api/nest/status');
    const d = await r.json();
    const ig = d.instagram || {};
    const yt = d.youtube || {};
    const anyActive = ig.is_running || yt.is_running;
    if (!anyActive) {
      if (nestPollTimer) { clearInterval(nestPollTimer); nestPollTimer = null; }
      const startBtn = document.getElementById('btnNestStart');
      const stopBtn = document.getElementById('btnNestStop');
      const status = document.getElementById('nestStatus');
      if (startBtn) startBtn.style.display = 'inline-flex';
      if (stopBtn) stopBtn.style.display = 'none';
      if (status) status.style.display = 'none';
      return;
    }
    const created = document.getElementById('nestCreated');
    const failed = document.getElementById('nestFailed');
    const rate = document.getElementById('nestRate');
    const totalCreated = (ig.accounts_created || 0) + (yt.accounts_created || 0);
    const totalFailed = (ig.accounts_failed || 0) + (yt.accounts_failed || 0);
    if (created) created.textContent = totalCreated;
    if (failed) failed.textContent = totalFailed;
    const activeProd = ig.is_running ? ig : yt;
    if (rate) rate.textContent = activeProd.accounts_per_hour || 0;

    if (nestStartTime) {
      const elapsed = Math.floor((Date.now() - nestStartTime) / 1000);
      const h = String(Math.floor(elapsed / 3600)).padStart(2, '0');
      const m = String(Math.floor((elapsed % 3600) / 60)).padStart(2, '0');
      const s = String(elapsed % 60).padStart(2, '0');
      const el = document.getElementById('nestElapsed');
      if (el) el.textContent = `${h}:${m}:${s}`;
    }

    nestPollTimer = setTimeout(pollNest, 5000);
  } catch (e) { /* silent */ }
}

/* ===== ARMORY ===== */
async function loadArmory() {
  try {
    const r = await fetch('/api/nest/armory');
    const data = await r.json();
    const igAccs = Array.isArray(data) ? data : (data.instagram || []);
    const ytAccs = data.youtube || [];
    const accs = igAccs.concat(ytAccs);
    const tbody = document.getElementById('armoryBody');
    const empty = document.getElementById('armoryEmpty');
    const count = document.getElementById('armoryCount');
    if (!tbody) return;

    tbody.innerHTML = '';
    if (!accs.length) {
      if (empty) empty.style.display = 'block';
      if (count) count.textContent = '(0)';
      return;
    }
    if (empty) empty.style.display = 'none';
    if (count) count.textContent = `(${accs.length})`;

    accs.forEach(a => {
      const tr = document.createElement('tr');
      const statusClass = a.status === 'active' || a.status === 'fresh' ? 'badge-success'
        : a.status === 'dead' ? 'badge-error' : 'badge-pending';
      const pf = (a.platform || 'ig').slice(0, 2).toUpperCase();
      tr.innerHTML = `
        <td>${a.username || '?'}</td>
        <td><span class="badge ${statusClass}">${a.status || '?'}</span></td>
        <td>${a.follows_used || 0}</td>
        <td>${a.has_cookies ? '●' : '○'}</td>
        <td>${a.created_at ? new Date(a.created_at).toLocaleDateString() : '?'}</td>
        <td>${pf}</td>
        <td><input type="checkbox" class="armory-check" value="${a.id}"></td>
      `;
      tbody.appendChild(tr);
    });
  } catch (e) { /* silent */ }
}

function toggleAllArmory() {
  const checked = document.getElementById('armorySelectAll')?.checked || false;
  document.querySelectorAll('.armory-check').forEach(c => c.checked = checked);
}

function showStrikePanel() {
  const checked = document.querySelectorAll('.armory-check:checked');
  const count = document.getElementById('strikeCount');
  if (count) count.textContent = checked.length;
  const panel = document.getElementById('strikePanel');
  if (panel) panel.style.display = 'block';
}

function hideStrikePanel() {
  const panel = document.getElementById('strikePanel');
  if (panel) panel.style.display = 'none';
}

async function executeStrike() {
  const ids = Array.from(document.querySelectorAll('.armory-check:checked')).map(c => c.value);
  const raw = document.getElementById('strikeTargets')?.value.trim() || '';
  const targets = raw.split(',').map(t => t.trim()).filter(t => t);
  if (!ids.length || !targets.length) {
    window.notify?.warning('Strike', 'Select accounts and enter targets');
    return;
  }

  const box = document.getElementById('strikeResult');
  if (box) {
    box.style.display = 'block';
    box.className = 'result-box info';
    box.textContent = `> STRIKE: ${ids.length} SLAVES / ${targets.length} TARGETS`;
  }

  // Determine platform from selected accounts
  const sel = document.querySelector('.armory-check:checked');
  const armoryData = sel ? sel.closest('tr')?.querySelector('td:nth-child(6)')?.textContent : '';
  const platform = (armoryData === 'YT' ? 'youtube' : 'instagram');
  try {
    const r = await fetch('/api/api-follow', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ platform, targets, account_ids: ids })
    });
    const d = await r.json();
    if (d.job_id) {
      if (box) box.textContent = `> STRIKE ${d.job_id} LAUNCHED`;
      const fill = document.getElementById('strikeProgressFill');
      const text = document.getElementById('strikeProgressText');
      if (fill) fill.style.width = '5%';
      if (text) text.textContent = 'STRIKING...';
      window.notify?.success('Strike', `Job ${d.job_id}: ${ids.length} slaves on ${targets.length} targets`);

      const poll = setInterval(async () => {
        try {
          const s = await fetch('/api/status/' + d.job_id);
          const sd = await s.json();
          if (sd.status === 'completed') {
            clearInterval(poll);
            if (box) { box.className = 'result-box success'; box.textContent = '> STRIKE COMPLETE'; }
            if (fill) fill.style.width = '100%';
            if (text) text.textContent = '100% // DONE';
            window.notify?.success('Strike', 'All operations complete');
          } else if (sd.status === 'failed') {
            clearInterval(poll);
            if (box) { box.className = 'result-box error'; box.textContent = '> STRIKE FAILED'; }
            window.notify?.error('Strike', 'Job failed');
          } else if (sd.done) {
            const pct = Math.min(90, (sd.done / Math.max(sd.total, 1)) * 100);
            if (fill) fill.style.width = pct + '%';
            if (text) text.textContent = `${sd.done}/${sd.total || '?'}`;
          }
        } catch (e) { /* silent */ }
      }, 3000);
    }
  } catch (e) {
    if (box) { box.className = 'result-box error'; box.textContent = '> ERROR: ' + e.message; }
  }
}

/* ===== ADVANCED ===== */
async function releaseSnakes() {
  const btn = event.target;
  btn.disabled = true;
  try {
    const r = await fetch('/api/slither', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        platform: document.getElementById('advPlatform')?.value || 'instagram',
        username: document.getElementById('advUsername')?.value.trim() || '',
        count: parseInt(document.getElementById('advCount')?.value, 10) || 1,
        priority: document.getElementById('advPriority')?.value || 'medium',
      })
    });
    const data = await r.json();
    const box = document.getElementById('advResult');
    if (box) {
      box.style.display = 'block';
      if (data.error) {
        box.className = 'result-box error';
        box.textContent = '> ERROR: ' + data.error;
        window.notify?.error('Deploy', data.error);
      } else {
        box.className = 'result-box success';
        box.textContent = '> JOB ' + (data.job_id || '?') + ' DEPLOYED';
        window.notify?.success('Deploy', `Job ${data.job_id} deployed`);
      }
    }
  } catch (e) {
    const box = document.getElementById('advResult');
    if (box) { box.style.display = 'block'; box.className = 'result-box error'; box.textContent = '> ERROR: ' + e.message; }
  }
  btn.disabled = false;
}

async function addSchedule() {
  try {
    const r = await fetch('/api/schedule', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        platform: document.getElementById('schedPlatform')?.value || 'instagram',
        username: document.getElementById('schedUsername')?.value.trim() || '',
        count: parseInt(document.getElementById('schedCount')?.value, 10) || 1,
        interval_minutes: parseInt(document.getElementById('schedInterval')?.value, 10) || 60,
        priority: document.getElementById('schedPrio')?.value || 'medium',
      })
    });
    const d = await r.json();
    const list = document.getElementById('scheduledList');
    if (list) list.textContent = d.message || 'SCHEDULED';
    window.notify?.success('Schedule', 'Task scheduled');
  } catch (e) {
    window.notify?.error('Schedule', e.message);
  }
}

async function loadHistory() {
  try {
    const r = await fetch('/api/history');
    const data = await r.json();
    const tbody = document.getElementById('historyBody');
    if (!tbody) return;
    tbody.innerHTML = '';
    (data.jobs || []).slice(0, 50).forEach(j => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${(j.id || '').slice(0, 8)}</td>
        <td>${j.platform || ''}</td>
        <td>${j.target || ''}</td>
        <td>${j.count || 0}</td>
        <td>${j.priority || ''}</td>
        <td><span class="badge ${j.status === 'completed' ? 'badge-success' : j.status === 'failed' ? 'badge-error' : 'badge-pending'}">${j.status || ''}</span></td>
        <td>${j.created_at ? new Date(j.created_at).toLocaleTimeString() : ''}</td>
      `;
      tbody.appendChild(tr);
    });
  } catch (e) { /* silent */ }
}

async function loadPool() {
  try {
    const r = await fetch('/api/pool/accounts');
    const data = await r.json();
    const accs = Array.isArray(data) ? data : (data.accounts || []);
    const stats = document.getElementById('poolStats');
    const tbody = document.getElementById('poolBody');
    if (stats) {
      const total = accs.length;
      const active = accs.filter(a => a.status === 'active' || a.status === 'fresh').length;
      stats.textContent = `TOTAL: ${total} | ACTIVE: ${active}`;
    }
    if (tbody) {
      tbody.innerHTML = '';
      accs.forEach(a => {
        const tr = document.createElement('tr');
        const statusClass = (a.status === 'active' || a.status === 'fresh') ? 'badge-success'
          : a.status === 'dead' ? 'badge-error' : 'badge-pending';
        tr.innerHTML = `
          <td>${a.username || '?'}</td>
          <td><span class="badge ${statusClass}">${a.status || '?'}</span></td>
          <td>${a.follows_used || 0}</td>
          <td>${a.max_follows || '?'}</td>
          <td>${a.has_cookies ? '●' : '○'}</td>
          <td>${a.created_at ? new Date(a.created_at).toLocaleDateString() : '?'}</td>
        `;
        tbody.appendChild(tr);
      });
    }
  } catch (e) { /* silent */ }
}

async function loadProxyStats2() {
  try {
    const r = await fetch('/api/proxy');
    const d = await r.json();
    const el = document.getElementById('proxyStats');
    if (el) {
      el.textContent = `ALIVE: ${d.alive || 0} | TOTAL: ${d.total || 0} | WARP: ${d.warp_active ? 'ON' : 'OFF'} | TOR: ${d.tor_active ? 'ON' : 'OFF'}`;
    }
  } catch (e) { /* silent */ }
}

async function loadEmails() {
  try {
    const r = await fetch('/api/emails');
    const data = await r.json();
    const tbody = document.getElementById('emailsBody');
    if (!tbody) return;
    tbody.innerHTML = '';
    (data.emails || []).forEach(e => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${e.address || ''}</td>
        <td>${e.platform || ''}</td>
        <td>${e.username || ''}</td>
        <td>${e.created_at ? new Date(e.created_at).toLocaleDateString() : ''}</td>
        <td>${e.status || ''}</td>
      `;
      tbody.appendChild(tr);
    });
  } catch (e) { /* silent */ }
}

/* ===== HELP MODAL ===== */
function showHelp() {
  const modal = document.getElementById('helpModal');
  if (modal) modal.classList.add('open');
}

function closeHelp() {
  const modal = document.getElementById('helpModal');
  if (modal) modal.classList.remove('open');
}

/* ===== WIZARD CLICK HANDLERS ===== */
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.wiz-step').forEach(el => {
    el.addEventListener('click', () => {
      const step = el.dataset.step;
      if (step) goStep(step);
    });
  });

  window.term?.info('SNAKE_BOTNET C2 initialised');
  window.term?.info(`Theme: ${THEME_LABELS[THEMES.indexOf(currentTheme)]}`);
  window.term?.info('Press Ctrl+K for command palette');
});

/* ===== KEYBOARD SHORTCUTS ===== */
document.addEventListener('keydown', (e) => {
  /* Alt+1..7 for direct panel nav */
  if (e.altKey && !e.ctrlKey && !e.metaKey) {
    const steps = ['welcome', 'system', 'proxies', 'farm', 'follow', 'nest', 'viewer', 'advanced'];
    const num = parseInt(e.key, 10);
    if (num >= 1 && num <= 8) {
      e.preventDefault();
      goStep(steps[num - 1]);
    }
  }

  /* Ctrl+T for theme cycle */
  if ((e.ctrlKey || e.metaKey) && e.key === 't') {
    if (!e.shiftKey) {
      e.preventDefault();
      cycleTheme();
    }
  }

  /* Ctrl+` for terminal toggle */
  if ((e.ctrlKey || e.metaKey) && e.key === '`') {
    e.preventDefault();
    window.term?.toggle();
  }

  /* ? for help */
  if (e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const active = document.activeElement;
    if (!active || active.tagName !== 'INPUT' && active.tagName !== 'TEXTAREA') {
      e.preventDefault();
      showHelp();
    }
  }
});

/* ===== MINI VIEWER (embedded in step 7) ===== */
async function loadMiniViewer() {
  try {
    const r = await fetch('/api/events');
    const d = await r.json();
    const events = d.events || [];
    const active = d.active_agents || [];
    document.getElementById('mvActive').textContent = active.length;
    let ok = 0, fail = 0;
    for (const e of events) {
      if (e.type === 'complete' && (e.data?.status === 'followed' || e.data?.status === 'account_created')) ok++;
      else if (e.type === 'error' || e.type === 'follow_error') fail++;
    }
    document.getElementById('mvOk').textContent = ok;
    document.getElementById('mvFail').textContent = fail;
    document.getElementById('miniViewerCount').textContent = events.length + ' events';

    const tbody = document.getElementById('miniViewerBody');
    const empty = document.getElementById('miniViewerEmpty');
    if (!tbody) return;
    tbody.innerHTML = '';
    if (!events.length) { if (empty) empty.style.display = 'block'; return; }
    if (empty) empty.style.display = 'none';

    const recent = events.slice(-100).reverse();
    for (const evt of recent) {
      const tr = document.createElement('tr');
      tr.className = `event-${evt.type}`;
      const agentId = (evt.agent_id || '?').slice(0, 16);
      const type = (evt.type || '?').slice(0, 6);
      const msg = (evt.data?.message || evt.data?.error || '').slice(0, 80);
      const ts = evt.ts ? new Date(evt.ts * 1000).toLocaleTimeString() : '?';
      tr.innerHTML = `<td>${agentId}</td><td>${type}</td><td>${escapeMini(msg)}</td><td>${ts}</td>`;
      tbody.appendChild(tr);
    }
  } catch (e) { /* silent */ }
}

function escapeMini(str) {
  const d = document.createElement('div');
  d.textContent = str;
  return d.innerHTML;
}
