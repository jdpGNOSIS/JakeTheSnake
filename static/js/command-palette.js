/* ============================================================
   Command Palette — Ctrl+K / Cmd+K
   Fuzzy search, keyboard navigation, action dispatch
   ============================================================ */

class CommandPalette {
  constructor() {
    this.overlay = null;
    this.input = null;
    this.results = null;
    this.open = false;
    this.commands = [];
    this.selectedIdx = -1;
    this._init();
  }

  register(id, name, icon, shortcut, action) {
    this.commands.push({ id, name, icon, shortcut, action });
  }

  _init() {
    this.overlay = document.createElement('div');
    this.overlay.className = 'command-palette-overlay';
    this.overlay.innerHTML = `
      <div class="command-palette">
        <input class="command-palette-input" type="text" placeholder="Type a command..." spellcheck="false" autocomplete="off">
        <div class="command-palette-results"></div>
        <div class="command-palette-footer">
          <span><kbd>↑</kbd><kbd>↓</kbd> navigate</span>
          <span><kbd>↵</kbd> execute</span>
          <span><kbd>ESC</kbd> close</span>
        </div>
      </div>
    `;

    document.body.appendChild(this.overlay);

    this.input = this.overlay.querySelector('.command-palette-input');
    this.results = this.overlay.querySelector('.command-palette-results');

    /* Bind events */
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        this.toggle();
      }
      if (e.key === 'Escape' && this.open) {
        this.close();
      }
    });

    this.overlay.addEventListener('click', (e) => {
      if (e.target === this.overlay) this.close();
    });

    this.input.addEventListener('input', () => this._search());
    this.input.addEventListener('keydown', (e) => this._navigate(e));

    /* Register default commands */
    this._registerDefaults();
  }

  _registerDefaults() {
    const steps = ['welcome', 'system', 'proxies', 'farm', 'follow', 'nest', 'advanced'];
    const names = ['INIT', 'SYSCHECK', 'PROXY', 'FARM', 'STRIKE', 'NEST', 'ADV'];

    steps.forEach((s, i) => {
      this.register(s, `Go to ${names[i]}`, '→', `Alt+${i + 1}`, () => {
        if (window.goStep) window.goStep(s);
      });
    });

    this.register('theme-cycle', 'Cycle Theme', '◈', 'Ctrl+T', () => {
      if (window.cycleTheme) window.cycleTheme();
    });

    this.register('toggle-term', 'Toggle Terminal', '⧩', 'Ctrl+`', () => {
      if (window.term) window.term.toggle();
    });

    this.register('toggle-sound', 'Toggle Sound', '♫', '', () => {
      if (window.notify) {
        window.notify.soundEnabled = !window.notify.soundEnabled;
        window.notify.info('Sound', window.notify.soundEnabled ? 'ON' : 'OFF');
      }
    });

    this.register('run-syscheck', 'Run System Check', '◉', '', () => {
      if (window.runSystemCheck) { window.runSystemCheck(); this.close(); }
    });

    this.register('help', 'Help / Commands', '?', '?', () => {
      if (window.showHelp) { window.showHelp(); this.close(); }
    });
  }

  toggle() {
    this.open ? this.close() : this.open();
  }

  open() {
    this.open = true;
    this.overlay.classList.add('open');
    this._search();
    setTimeout(() => this.input.focus(), 50);
  }

  close() {
    this.open = false;
    this.overlay.classList.remove('open');
    this.input.blur();
  }

  _search() {
    const query = this.input.value.toLowerCase().trim();
    let results;

    if (!query) {
      results = this.commands.slice(0, 12);
    } else {
      /* Fuzzy-ish matching */
      results = this.commands
        .map(c => {
          const name = c.name.toLowerCase();
          const score = this._fuzzyScore(name, query);
          return { ...c, score };
        })
        .filter(c => c.score > 0)
        .sort((a, b) => b.score - a.score)
        .slice(0, 12);
    }

    this.selectedIdx = -1;
    this._renderResults(results);
  }

  _fuzzyScore(text, query) {
    let score = 0;
    let qi = 0;
    for (let i = 0; i < text.length && qi < query.length; i++) {
      if (text[i] === query[qi]) {
        score += 1 + (qi === 0 ? 2 : 0);
        qi++;
      } else {
        score -= 0.5;
      }
    }
    return qi === query.length ? Math.max(score, 1) : 0;
  }

  _renderResults(results) {
    this.results.innerHTML = results.map((r, i) => `
      <div class="cmd-item ${i === this.selectedIdx ? 'active' : ''}" data-idx="${i}">
        <span class="cmd-icon">${r.icon || '·'}</span>
        <span class="cmd-name">${r.name}</span>
        <span class="cmd-shortcut">${r.shortcut || ''}</span>
      </div>
    `).join('');

    this.results.querySelectorAll('.cmd-item').forEach(el => {
      el.addEventListener('click', () => {
        const idx = parseInt(el.dataset.idx, 10);
        if (results[idx]) {
          results[idx].action();
          this.close();
        }
      });
      el.addEventListener('mouseenter', () => {
        this.selectedIdx = parseInt(el.dataset.idx, 10);
        this._highlightSelected();
      });
    });
  }

  _navigate(e) {
    const items = this.results.querySelectorAll('.cmd-item');

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      this.selectedIdx = Math.min(this.selectedIdx + 1, items.length - 1);
      this._highlightSelected();
      this._scrollToSelected();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      this.selectedIdx = Math.max(this.selectedIdx - 1, 0);
      this._highlightSelected();
      this._scrollToSelected();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const active = this.results.querySelector('.cmd-item.active');
      if (active) active.click();
    }
  }

  _highlightSelected() {
    this.results.querySelectorAll('.cmd-item').forEach((el, i) => {
      el.classList.toggle('active', i === this.selectedIdx);
    });
  }

  _scrollToSelected() {
    const active = this.results.querySelector('.cmd-item.active');
    if (active) active.scrollIntoView({ block: 'nearest' });
  }
}

window.palette = new CommandPalette();
