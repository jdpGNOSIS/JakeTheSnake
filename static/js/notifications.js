/* ============================================================
   Toast Notification System
   Stacking, auto-dismiss, progress bars, sound effects
   ============================================================ */

class NotificationSystem {
  constructor() {
    this.container = null;
    this.sounds = {};
    this.soundEnabled = false;
    this._init();
  }

  _init() {
    this.container = document.createElement('div');
    this.container.className = 'toast-container';
    document.body.appendChild(this.container);

    /* Preload sounds (Web Audio oscillators — no files needed) */
    try {
      this.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    } catch (e) {
      this.audioCtx = null;
    }
  }

  _playSound(type) {
    if (!this.audioCtx || !this.soundEnabled) return;
    try {
      const osc = this.audioCtx.createOscillator();
      const gain = this.audioCtx.createGain();
      osc.connect(gain);
      gain.connect(this.audioCtx.destination);

      switch (type) {
        case 'success':
          osc.frequency.setValueAtTime(880, this.audioCtx.currentTime);
          osc.frequency.setValueAtTime(1100, this.audioCtx.currentTime + 0.08);
          gain.gain.setValueAtTime(0.08, this.audioCtx.currentTime);
          gain.gain.exponentialRampToValueAtTime(0.001, this.audioCtx.currentTime + 0.2);
          osc.start(this.audioCtx.currentTime);
          osc.stop(this.audioCtx.currentTime + 0.2);
          break;
        case 'error':
          osc.type = 'sawtooth';
          osc.frequency.setValueAtTime(200, this.audioCtx.currentTime);
          osc.frequency.setValueAtTime(150, this.audioCtx.currentTime + 0.15);
          gain.gain.setValueAtTime(0.06, this.audioCtx.currentTime);
          gain.gain.exponentialRampToValueAtTime(0.001, this.audioCtx.currentTime + 0.3);
          osc.start(this.audioCtx.currentTime);
          osc.stop(this.audioCtx.currentTime + 0.3);
          break;
        case 'warning':
          osc.frequency.setValueAtTime(600, this.audioCtx.currentTime);
          osc.frequency.setValueAtTime(400, this.audioCtx.currentTime + 0.1);
          gain.gain.setValueAtTime(0.06, this.audioCtx.currentTime);
          gain.gain.exponentialRampToValueAtTime(0.001, this.audioCtx.currentTime + 0.25);
          osc.start(this.audioCtx.currentTime);
          osc.stop(this.audioCtx.currentTime + 0.25);
          break;
        default:
          osc.frequency.setValueAtTime(660, this.audioCtx.currentTime);
          gain.gain.setValueAtTime(0.05, this.audioCtx.currentTime);
          gain.gain.exponentialRampToValueAtTime(0.001, this.audioCtx.currentTime + 0.15);
          osc.start(this.audioCtx.currentTime);
          osc.stop(this.audioCtx.currentTime + 0.15);
      }
    } catch (e) { /* audio not critical */ }
  }

  show(title, message, type = 'info', duration = 4000) {
    const icons = {
      info: '◇',
      success: '◆',
      warning: '△',
      error: '▲'
    };

    const el = document.createElement('div');
    el.className = `toast toast-${type}`;
    el.innerHTML = `
      <span class="toast-icon">${icons[type] || '◇'}</span>
      <div class="toast-body">
        <div class="toast-title">${this._escape(title)}</div>
        <div class="toast-msg">${this._escape(message)}</div>
        <div class="toast-progress"><div class="bar"></div></div>
      </div>
    `;

    this.container.appendChild(el);

    /* Animate progress bar */
    const bar = el.querySelector('.bar');
    if (bar) {
      bar.style.animationDuration = (duration / 1000) + 's';
    }

    this._playSound(type);

    /* Auto-dismiss */
    setTimeout(() => {
      el.classList.add('toast-out');
      setTimeout(() => {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 300);
    }, duration);

    return el;
  }

  info(title, msg) { return this.show(title, msg, 'info', 4000); }
  success(title, msg) { return this.show(title, msg, 'success', 4000); }
  warning(title, msg) { return this.show(title, msg, 'warning', 5000); }
  error(title, msg) { return this.show(title, msg, 'error', 6000); }

  _escape(str) {
    const d = document.createElement('div');
    d.textContent = String(str);
    return d.innerHTML;
  }
}

window.notify = new NotificationSystem();
