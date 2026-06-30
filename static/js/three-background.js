/* ============================================================
   3D Particle Network Background — Three.js
   Neural net / botnet aesthetic with mouse interaction
   ============================================================ */

class ParticleBackground {
  constructor() {
    this.scene = null;
    this.camera = null;
    this.renderer = null;
    this.particles = null;
    this.lines = null;
    this.mouse = { x: 0, y: 0 };
    this.target = { x: 0, y: 0 };
    this.particleCount = 2500;
    this.connectionDist = 120;
    this.clock = new THREE.Clock();
    this.particleData = [];
    this.running = false;
    this.width = window.innerWidth;
    this.height = window.innerHeight;
  }

  init() {
    try {
      this.scene = new THREE.Scene();
      this.camera = new THREE.PerspectiveCamera(75, this.width / this.height, 0.1, 1000);
      this.camera.position.z = 250;

      this.renderer = new THREE.WebGLRenderer({
        canvas: document.getElementById('bg-canvas'),
        alpha: true,
        antialias: false,
        powerPreference: 'low-power'
      });
      this.renderer.setSize(this.width, this.height);
      this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));

      this._createParticles();
      this._bindEvents();

      this.running = true;
      this._animate();
    } catch (e) {
      console.warn('[BG] Three.js init failed:', e.message);
      document.getElementById('bg-canvas').style.display = 'none';
    }
  }

  _createParticles() {
    const positions = new Float32Array(this.particleCount * 3);
    const colors = new Float32Array(this.particleCount * 3);
    const sizes = new Float32Array(this.particleCount);

    const primary = this._getThemeColor();

    for (let i = 0; i < this.particleCount; i++) {
      const i3 = i * 3;
      positions[i3] = (Math.random() - 0.5) * 400;
      positions[i3 + 1] = (Math.random() - 0.5) * 300;
      positions[i3 + 2] = (Math.random() - 0.5) * 200;

      const dist = Math.sqrt(positions[i3] ** 2 + positions[i3 + 1] ** 2 + positions[i3 + 2] ** 2);
      const brightness = 0.3 + 0.7 * (1 - dist / 300);
      colors[i3] = primary.r * brightness;
      colors[i3 + 1] = primary.g * brightness;
      colors[i3 + 2] = primary.b * brightness;

      sizes[i] = 0.5 + Math.random() * 1.5;

      this.particleData.push({
        vx: (Math.random() - 0.5) * 0.15,
        vy: (Math.random() - 0.5) * 0.15,
        vz: (Math.random() - 0.5) * 0.1,
        phase: Math.random() * Math.PI * 2,
      });
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    geometry.setAttribute('size', new THREE.BufferAttribute(sizes, 1));

    const material = new THREE.PointsMaterial({
      size: 1.8,
      vertexColors: true,
      transparent: true,
      opacity: 0.7,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });

    this.particles = new THREE.Points(geometry, material);
    this.scene.add(this.particles);

    /* Line geometry (init empty, updated per frame) */
    const lineGeo = new THREE.BufferGeometry();
    const maxLines = 3000;
    const linePos = new Float32Array(maxLines * 6);
    lineGeo.setAttribute('position', new THREE.BufferAttribute(linePos, 3));
    lineGeo.setDrawRange(0, 0);

    const lineMat = new THREE.LineBasicMaterial({
      color: new THREE.Color(primary.r, primary.g, primary.b),
      transparent: true,
      opacity: 0.08,
      blending: THREE.AdditiveBlending,
    });

    this.lines = new THREE.LineSegments(lineGeo, lineMat);
    this.scene.add(this.lines);
  }

  _getThemeColor() {
    const style = getComputedStyle(document.documentElement);
    const c = style.getPropertyValue('--primary').trim();
    if (c.startsWith('#')) {
      const r = parseInt(c.slice(1, 3), 16) / 255;
      const g = parseInt(c.slice(3, 5), 16) / 255;
      const b = parseInt(c.slice(5, 7), 16) / 255;
      return { r, g, b };
    }
    return { r: 0.2, g: 1, b: 0.2 };
  }

  _bindEvents() {
    window.addEventListener('resize', () => {
      this.width = window.innerWidth;
      this.height = window.innerHeight;
      if (this.camera && this.renderer) {
        this.camera.aspect = this.width / this.height;
        this.camera.updateProjectionMatrix();
        this.renderer.setSize(this.width, this.height);
      }
    });

    document.addEventListener('mousemove', (e) => {
      this.target.x = (e.clientX / this.width) * 2 - 1;
      this.target.y = -(e.clientY / this.height) * 2 + 1;
    });

    document.addEventListener('touchmove', (e) => {
      const t = e.touches[0];
      if (t) {
        this.target.x = (t.clientX / this.width) * 2 - 1;
        this.target.y = -(t.clientY / this.height) * 2 + 1;
      }
    }, { passive: true });
  }

  _animate() {
    if (!this.running) return;

    requestAnimationFrame(() => this._animate());

    const elapsed = this.clock.getElapsedTime();

    /* Smooth mouse follow */
    this.mouse.x += (this.target.x - this.mouse.x) * 0.05;
    this.mouse.y += (this.target.y - this.mouse.y) * 0.05;

    /* Rotate scene slightly based on mouse */
    if (this.particles) {
      this.particles.rotation.x = this.mouse.y * 0.06;
      this.particles.rotation.y = this.mouse.x * 0.08;
    }

    /* Update particle positions with gentle drift */
    const pos = this.particles?.geometry.attributes.position;
    if (pos) {
      const array = pos.array;
      for (let i = 0; i < this.particleCount; i++) {
        const i3 = i * 3;
        const d = this.particleData[i];
        array[i3] += Math.sin(elapsed * 0.3 + d.phase) * 0.02;
        array[i3 + 1] += Math.cos(elapsed * 0.2 + d.phase * 1.3) * 0.02;
        array[i3 + 2] += Math.sin(elapsed * 0.15 + d.phase * 0.7) * 0.01;

        /* Wrap around edges */
        if (array[i3] > 200) array[i3] = -200;
        if (array[i3] < -200) array[i3] = 200;
        if (array[i3 + 1] > 150) array[i3 + 1] = -150;
        if (array[i3 + 1] < -150) array[i3 + 1] = 150;
        if (array[i3 + 2] > 100) array[i3 + 2] = -100;
        if (array[i3 + 2] < -100) array[i3 + 2] = 100;
      }
      pos.needsUpdate = true;
    }

    /* Update connection lines */
    this._updateLines(pos);

    if (this.renderer && this.scene && this.camera) {
      this.renderer.render(this.scene, this.camera);
    }
  }

  _updateLines(pos) {
    if (!pos || !this.lines) return;
    const array = pos.array;
    const linePos = this.lines.geometry.attributes.position.array;
    let lineIdx = 0;
    const maxLines = linePos.length / 6;

    const primary = this._getThemeColor();
    const distSq = this.connectionDist * this.connectionDist;

    /* Spatial hash for efficiency — check only nearby particles */
    const cellSize = this.connectionDist * 2;
    const cells = new Map();

    for (let i = 0; i < this.particleCount; i++) {
      const i3 = i * 3;
      const cx = Math.floor(array[i3] / cellSize);
      const cy = Math.floor(array[i3 + 1] / cellSize);
      const cz = Math.floor(array[i3 + 2] / cellSize);
      const key = `${cx},${cy},${cz}`;
      if (!cells.has(key)) cells.set(key, []);
      cells.get(key).push(i);
    }

    const checked = new Set();

    for (let i = 0; i < this.particleCount && lineIdx < maxLines; i++) {
      const i3 = i * 3;
      const cx = Math.floor(array[i3] / cellSize);
      const cy = Math.floor(array[i3 + 1] / cellSize);
      const cz = Math.floor(array[i3 + 2] / cellSize);

      for (let dx = -1; dx <= 1 && lineIdx < maxLines; dx++) {
        for (let dy = -1; dy <= 1 && lineIdx < maxLines; dy++) {
          for (let dz = -1; dz <= 1 && lineIdx < maxLines; dz++) {
            const key = `${cx + dx},${cy + dy},${cz + dz}`;
            const cell = cells.get(key);
            if (!cell) continue;

            for (const j of cell) {
              if (j <= i) continue;
              const key2 = `${Math.min(i, j)},${Math.max(i, j)}`;
              if (checked.has(key2)) continue;
              checked.add(key2);

              const j3 = j * 3;
              const dx = array[i3] - array[j3];
              const dy = array[i3 + 1] - array[j3 + 1];
              const dz = array[i3 + 2] - array[j3 + 2];
              const d2 = dx * dx + dy * dy + dz * dz;

              if (d2 < distSq) {
                const li = lineIdx * 6;
                linePos[li] = array[i3];
                linePos[li + 1] = array[i3 + 1];
                linePos[li + 2] = array[i3 + 2];
                linePos[li + 3] = array[j3];
                linePos[li + 4] = array[j3 + 1];
                linePos[li + 5] = array[j3 + 2];
                lineIdx++;
              }
            }
          }
        }
      }
    }

    this.lines.geometry.setDrawRange(0, lineIdx * 2);
    this.lines.geometry.attributes.position.needsUpdate = true;

    /* Pulse opacity based on mouse */
    const mouseInfluence = Math.abs(this.mouse.x) + Math.abs(this.mouse.y);
    this.lines.material.opacity = 0.04 + mouseInfluence * 0.04;
  }

  refreshTheme() {
    const primary = this._getThemeColor();
    const color = new THREE.Color(primary.r, primary.g, primary.b);

    if (this.lines) {
      this.lines.material.color.copy(color);
    }

    if (this.particles) {
      const colors = this.particles.geometry.attributes.color;
      if (colors) {
        const array = colors.array;
        for (let i = 0; i < this.particleCount; i++) {
          const i3 = i * 3;
          const pos = this.particles.geometry.attributes.position.array;
          const dist = Math.sqrt(pos[i3] ** 2 + pos[i3 + 1] ** 2 + pos[i3 + 2] ** 2);
          const brightness = 0.3 + 0.7 * (1 - dist / 300);
          array[i3] = primary.r * brightness;
          array[i3 + 1] = primary.g * brightness;
          array[i3 + 2] = primary.b * brightness;
        }
        colors.needsUpdate = true;
      }
    }
  }

  destroy() {
    this.running = false;
    if (this.renderer) {
      this.renderer.dispose();
      this.renderer = null;
    }
    this.scene = null;
    this.camera = null;
    this.particles = null;
    this.lines = null;
  }
}

/* Singleton */
window.particleBG = new ParticleBackground();
