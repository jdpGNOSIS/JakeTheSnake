/* ============================================================
   Terminal Logger — real-time console with ANSI color support
   ============================================================ */

class TerminalLogger {
  constructor() {
    this.el = null;
    this.body = null;
    this.countEl = null;
    this.minimized = false;
    this.logs = [];
    this.maxLogs = 500;
    this.filter = null; /* null = all, or 'error', 'warning', etc */
    this._init();
  }

  _init() {
    this.el = document.createElement('div');
    this.el.className = 'terminal-logger';
    this.el.style.height = '140px';
    this.el.innerHTML = `
      <div class="logger-header">
        <div class="logger-title">
          <span>⧩ TERMINAL LOG</span>
          <span class="dot-count" id="logCount">0</span>
        </div>
        <div class="logger-actions">
          <button class="btn btn-sm" data-action="filter" title="Filter">⧨</button>
          <button class="btn btn-sm" data-action="clear" title="Clear">⌧</button>
          <button class="btn btn-sm" data-action="toggle" title="Minimize">_</button>
        </div>
      </div>
      <div class="logger-body"></div>
    `;

    document.body.appendChild(this.el);

    this.body = this.el.querySelector('.logger-body');
    this.countEl = this.el.querySelector('#logCount');

    /* Event handlers */
    this.el.querySelector('[data-action="toggle"]').addEventListener('click', (e) => {
      e.stopPropagation();
      this.toggle();
    });

    this.el.querySelector('[data-action="clear"]').addEventListener('click', (e) => {
      e.stopPropagation();
      this.clear();
    });

    this.el.querySelector('[data-action="filter"]').addEventListener('click', (e) => {
      e.stopPropagation();
      this._cycleFilter();
    });

    this.el.querySelector('.logger-header').addEventListener('dblclick', () => this.toggle());

    /* Intercept console */
    this._hijackConsole();
  }

  _hijackConsole() {
    const self = this;
    const origLog = console.log;
    const origWarn = console.warn;
    const origError = console.error;
    const origInfo = console.info;

    console.log = function(...args) {
      self._addLog(args.join(' '), 'log');
      origLog.apply(console, args);
    };

    console.warn = function(...args) {
      self._addLog(args.join(' '), 'warning');
      origWarn.apply(console, args);
    };

    console.error = function(...args) {
      self._addLog(args.join(' '), 'error');
      origError.apply(console, args);
    };

    console.info = function(...args) {
      self._addLog(args.join(' '), 'info');
      origInfo.apply(console, args);
    };
  }

  _addLog(text, level = 'log') {
    const entry = {
      text: String(text),
      level,
      time: new Date().toLocaleTimeString(),
    };

    this.logs.push(entry);
    if (this.logs.length > this.maxLogs) {
      this.logs.shift();
    }

    this._render();
    this._updateCount();
    this._autoScroll();
  }

  _render() {
    if (!this.body) return;
    const filtered = this.filter
      ? this.logs.filter(l => l.level === this.filter)
      : this.logs;

    const visible = filtered.slice(-100);
    this.body.innerHTML = visible.map(l => {
      const cls = `log-${l.level === 'log' ? '' : l.level}`;
      const prefix = l.level === 'error' ? '⨯' : l.level === 'warning' ? '⚠' : l.level === 'info' ? 'ℹ' : '·';
      return `<div class="log-line ${cls}">[${l.time}] ${prefix} ${this._escape(l.text)}</div>`;
    }).join('');
  }

  _updateCount() {
    if (this.countEl) {
      this.countEl.textContent = this.logs.length;
    }
  }

  _autoScroll() {
    if (this.body && !this.minimized) {
      this.body.scrollTop = this.body.scrollHeight;
    }
  }

  _cycleFilter() {
    const modes = [null, 'error', 'warning', 'info'];
    const labels = ['ALL', 'ERRORS', 'WARNS', 'INFO'];
    const idx = modes.indexOf(this.filter);
    this.filter = modes[(idx + 1) % modes.length];
    const label = labels[(idx + 1) % modes.length];
    this._render();
    const btn = this.el.querySelector('[data-action="filter"]');
    if (btn) btn.textContent = label;
    this._addLog(`Filter: ${label}`, 'info');
  }

  toggle() {
    this.minimized = !this.minimized;
    this.el.classList.toggle('minimized', this.minimized);
    if (!this.minimized) this._autoScroll();
  }

  clear() {
    this.logs = [];
    this._render();
    this._updateCount();
  }

  _escape(str) {
    const d = document.createElement('div');
    d.textContent = String(str);
    return d.innerHTML;
  }

  log(msg) { this._addLog(msg, 'log'); }
  info(msg) { this._addLog(msg, 'info'); }
  warn(msg) { this._addLog(msg, 'warning'); }
  error(msg) { this._addLog(msg, 'error'); }
  success(msg) { this._addLog(`✔ ${msg}`, 'success'); }
}

window.term = new TerminalLogger();
