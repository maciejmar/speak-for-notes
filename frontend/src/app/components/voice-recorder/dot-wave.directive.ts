import { AfterViewInit, Directive, ElementRef, Input, NgZone, OnDestroy } from '@angular/core';

export type WaveStyle = 'dots' | 'mesh' | 'cube';

type Painter = (time: number) => void;

interface MeshNode { layer: number; u: number; v: number; speed: number; size: number; }

@Directive({ selector: 'canvas[dotWave]', standalone: true })
export class DotWaveDirective implements AfterViewInit, OnDestroy {
  private readonly reduced = matchMedia('(prefers-reduced-motion: reduce)');
  private observer?: ResizeObserver;
  private ctx?: CanvasRenderingContext2D;
  private width = 0;
  private height = 0;
  private live = false;
  private style: WaveStyle = 'dots';
  private frame = 0;
  private last = 0;
  private paint?: Painter;

  constructor(private element: ElementRef<HTMLCanvasElement>, private zone: NgZone) {}

  @Input() set dotWave(active: boolean) {
    this.live = active;
    this.refresh();
  }

  @Input() set waveStyle(style: WaveStyle) {
    this.style = style === 'mesh' || style === 'cube' ? style : 'dots';
    this.build();
  }

  ngAfterViewInit(): void {
    const canvas = this.element.nativeElement;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    this.ctx = ctx;
    this.zone.runOutsideAngular(() => {
      this.observer = new ResizeObserver(([entry]) => {
        const { width, height } = entry.contentRect;
        const scale = Math.min(devicePixelRatio, 2);
        canvas.width = Math.round(width * scale);
        canvas.height = Math.round(height * scale);
        ctx.setTransform(scale, 0, 0, scale, 0, 0);
        this.width = width;
        this.height = height;
        this.build();
      });
      this.observer.observe(canvas);
      this.reduced.addEventListener('change', this.refresh);
    });
  }

  private build(): void {
    const ctx = this.ctx;
    if (!ctx || !this.width || !this.height) return;
    this.paint = this.style === 'mesh' ? this.meshPainter(ctx, this.width, this.height)
      : this.style === 'cube' ? this.cubePainter(ctx, this.width, this.height)
      : this.dotPainter(ctx, this.width, this.height);
    this.refresh();
  }

  private dotPainter(ctx: CanvasRenderingContext2D, width: number, height: number): Painter {
    const pitch = width < 600 ? 12 : 15;
    const colors = ['#d4aca2', '#f39d9f', '#fa7923', '#fff1de'];
    return time => {
      ctx.clearRect(0, 0, width, height);
      const phase = time * 0.0016;
      for (let x = pitch / 2; x < width; x += pitch) {
        const u = x / width;
        const crest = 0.5 + 0.23 * Math.sin(7 * u - phase) + 0.1 * Math.sin(11 * u - phase * 0.6);
        for (let y = pitch / 2; y < height; y += pitch) {
          const distance = y / height - crest;
          const pulse = Math.exp(-30 * distance * distance) * (0.65 + 0.35 * Math.cos(10 * u - phase * 2));
          const radius = 1.15 + pitch * 0.28 * pulse;
          ctx.globalAlpha = 0.32 + pulse * 0.65;
          ctx.fillStyle = colors[Math.floor(pulse * 3.99)];
          ctx.beginPath();
          ctx.arc(x, y, radius, 0, 2 * Math.PI);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    };
  }

  /** Falujące wstęgi siatki w perspektywie z węzłami połączonymi liniami. */
  private meshPainter(ctx: CanvasRenderingContext2D, width: number, height: number): Painter {
    const small = width < 600;
    const cols = small ? 48 : 80;
    const threads = small ? 12 : 18;
    const layers = [
      { base: 0.12, amp: 0.09, half: 0.14, hue: '#2f6f9c', seed: 0.0 },
      { base: 0.34, amp: 0.12, half: 0.20, hue: '#4aa8d8', seed: 1.9 },
      { base: 0.55, amp: 0.13, half: 0.22, hue: '#6cc8f0', seed: 3.7 },
      { base: 0.76, amp: 0.11, half: 0.20, hue: '#8fdcff', seed: 5.3 },
      { base: 0.95, amp: 0.08, half: 0.16, hue: '#4aa8d8', seed: 2.6 },
    ];
    const random = mulberry(7);
    const count = Math.round(Math.min(95, Math.max(30, (width * height) / 5500)));
    const nodes: MeshNode[] = Array.from({ length: count }, () => ({
      layer: Math.floor(random() * layers.length),
      u: random() * 1.1 - 0.05,
      v: random() * 2 - 1,
      speed: 0.00002 + random() * 0.00004,
      size: 0.6 + random() * 1.6,
    }));
    const link = small ? 80 : 125;

    const point = (layer: number, u: number, v: number, t: number): [number, number, number] => {
      const L = layers[layer];
      const phase = u * 5.2 + t + L.seed;
      const centre = height * (L.base + L.amp * Math.sin(phase) + L.amp * 0.45 * Math.sin(u * 11 - t * 1.4 + L.seed));
      const twist = Math.sin(u * 3.3 + t * 0.8 + L.seed * 2);
      const depth = Math.cos(u * 3.3 + t * 0.8 + L.seed * 2);
      const half = height * L.half;
      const x = u * width + v * half * 0.45 * depth;
      const y = centre + v * half * twist;
      return [x, y, twist];
    };

    return time => {
      ctx.clearRect(0, 0, width, height);
      const t = time * 0.0007;
      ctx.globalCompositeOperation = 'lighter';
      ctx.lineWidth = 0.8;

      layers.forEach((L, li) => {
        ctx.strokeStyle = L.hue;
        // Nitki wzdłuż wstęgi.
        for (let k = 0; k < threads; k++) {
          const v = -1 + (2 * k) / (threads - 1);
          ctx.globalAlpha = 0.12 + 0.3 * (1 - v * v);
          ctx.beginPath();
          for (let c = 0; c <= cols; c++) {
            const [x, y] = point(li, -0.05 + (1.1 * c) / cols, v, t);
            if (c) ctx.lineTo(x, y); else ctx.moveTo(x, y);
          }
          ctx.stroke();
        }
        // Nitki w poprzek – jaśniejsze tam, gdzie wstęga zwraca się do widza.
        for (let c = 0; c <= cols; c++) {
          const u = -0.05 + (1.1 * c) / cols;
          const [x0, y0, face] = point(li, u, -1, t);
          const [x1, y1] = point(li, u, 1, t);
          ctx.globalAlpha = 0.05 + 0.26 * Math.abs(face);
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x1, y1);
          ctx.stroke();
        }
      });

      // Węzły płyną po wstęgach.
      const spots = nodes.map(n => {
        const u = ((n.u + time * n.speed) % 1.1 + 1.1) % 1.1 - 0.05;
        const [x, y] = point(n.layer, u, n.v, t);
        return { x, y, size: n.size };
      });

      ctx.strokeStyle = '#c4efff';
      ctx.lineWidth = 0.7;
      for (let i = 0; i < spots.length; i++) {
        for (let j = i + 1; j < spots.length; j++) {
          const dx = spots[i].x - spots[j].x;
          const dy = spots[i].y - spots[j].y;
          const d = Math.hypot(dx, dy);
          if (d > link) continue;
          ctx.globalAlpha = 0.55 * (1 - d / link);
          ctx.beginPath();
          ctx.moveTo(spots[i].x, spots[i].y);
          ctx.lineTo(spots[j].x, spots[j].y);
          ctx.stroke();
        }
      }

      for (const s of spots) {
        const glow = ctx.createRadialGradient(s.x, s.y, 0, s.x, s.y, s.size * 5);
        glow.addColorStop(0, '#9fe8ffaa');
        glow.addColorStop(1, '#9fe8ff00');
        ctx.globalAlpha = 1;
        ctx.fillStyle = glow;
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.size * 5, 0, 2 * Math.PI);
        ctx.fill();
        ctx.fillStyle = '#eafcff';
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.size, 0, 2 * Math.PI);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = 'source-over';
    };
  }

  /** Siatka 3D w obracającym się sześcianie, przez którą biegnie fala zaburzenia. */
  private cubePainter(ctx: CanvasRenderingContext2D, width: number, height: number): Painter {
    const small = width < 600;
    const n = small ? 8 : 10;
    // Na szerokim ekranie kostka stoi nad kołem z portretem (prawa kolumna 42%),
    // a jej dolny wierzchołek wypada nieco poniżej nagłówka („Czuwam”).
    const maxSize = small ? Math.min(width * 0.3, height * 0.17) : Math.min(width * 0.12, height * 0.3);
    const cx = small ? width / 2 : width * 0.8;
    const pitch = -0.32;
    const canvas = this.element.nativeElement;
    let floor = 0;
    let checked = Number.NEGATIVE_INFINITY;
    const measureFloor = (time: number): number => {
      if (small) return 0;
      if (time >= checked && time - checked < 500) return floor;
      checked = time;
      const heading = canvas.parentElement?.querySelector('.controls h2');
      const box = heading?.getBoundingClientRect();
      if (box?.height) floor = box.bottom - canvas.getBoundingClientRect().top + height * 0.04;
      return floor;
    };
    const source = [-0.75, 0.55, -0.65];
    const lattice: number[][] = [];
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) for (let k = 0; k < n; k++) {
      lattice.push([-1 + (2 * i) / (n - 1), -1 + (2 * j) / (n - 1), -1 + (2 * k) / (n - 1)]);
    }
    const corners = [-1, 1].flatMap(x => [-1, 1].flatMap(y => [-1, 1].map(z => [x, y, z])));
    const edges = corners.flatMap((a, i) => corners
      .map((b, j) => [i, j] as const)
      .filter(([, j]) => j > i && a.filter((v, d) => v !== corners[j][d]).length === 1));

    const [sp, cp] = [Math.sin(pitch), Math.cos(pitch)];
    const rotator = (yaw: number) => {
      const [sy, cyw] = [Math.sin(yaw), Math.cos(yaw)];
      return (x: number, y: number, z: number): [number, number, number] => {
        const x1 = x * cyw + z * sy, z1 = -x * sy + z * cyw;
        return [x1, y * cp - z1 * sp, y * sp + z1 * cp];
      };
    };
    // Pionowy zasięg rzutu kostki (dla rozmiaru 1): najniżej i najwyżej położony wierzchołek.
    const extent = (rotate: ReturnType<typeof rotator>) => {
      const ys = corners.map(([x, y, z]) => { const [, ry, rz] = rotate(x, y, z); return ry * 4 / (4 + rz); });
      return [Math.min(...ys), Math.max(...ys)];
    };
    let tallest = 0;
    for (let a = 0; a < 2 * Math.PI; a += 0.1) {
      const [lo, hi] = extent(rotator(a));
      tallest = Math.max(tallest, hi - lo);
    }

    return time => {
      ctx.clearRect(0, 0, width, height);
      const t = time * 0.001;
      const rotate = rotator(0.62 + t * 0.12);
      const ground = measureFloor(time);
      const size = ground > 0 ? Math.min(maxSize, (ground - height * 0.03) / tallest) : maxSize;
      const cy = ground > 0 ? ground - extent(rotate)[1] * size : small ? height * 0.24 : height * 0.57;
      const cell = (2 / (n - 1)) * size;
      const project = (x: number, y: number, z: number): [number, number, number] => {
        const [rx, ry, rz] = rotate(x, y, z);
        const f = 4 / (4 + rz);
        return [cx + rx * size * f, cy + ry * size * f, f];
      };

      ctx.globalCompositeOperation = 'lighter';
      for (const [x, y, z] of lattice) {
        const dx = x - source[0], dy = y - source[1], dz = z - source[2];
        const r = Math.hypot(dx, dy, dz);
        const wave = Math.sin(r * 5.5 - t * 3.2) * Math.exp(-r * 0.35);
        const [px, py, f] = project(x, y, z);
        const [vx, vy] = rotate(dx, dy, dz);
        const depth = (f - 0.8) / 0.4;
        const a = cell * f * (0.1 + 0.17 * Math.abs(wave));
        ctx.globalAlpha = 0.12 + 0.4 * depth * (0.4 + 0.6 * Math.abs(wave));
        ctx.fillStyle = wave > 0 ? '#5fe3c0' : '#3fb7a4';
        ctx.beginPath();
        ctx.ellipse(px, py, a, a * (0.3 + 0.35 * (1 - Math.abs(wave))), Math.atan2(vy, vx) + Math.PI / 2, 0, 2 * Math.PI);
        ctx.fill();
        // Pomarańczowe iskry tam, gdzie fala się łamie.
        const spark = Math.max(0, -wave);
        if (spark > 0.12) {
          const [qx, qy] = project(x + 0.5 / (n - 1), y + 0.5 / (n - 1), z);
          ctx.globalAlpha = Math.min(1, spark * (0.7 + 0.6 * depth));
          ctx.fillStyle = '#ff9a3c';
          ctx.beginPath();
          ctx.arc(qx, qy, 0.9 + 1.8 * spark * f, 0, 2 * Math.PI);
          ctx.fill();
        }
      }
      ctx.globalCompositeOperation = 'source-over';

      ctx.strokeStyle = '#dfe9f5';
      ctx.lineWidth = 0.6;
      ctx.globalAlpha = 0.28;
      ctx.beginPath();
      for (const [i, j] of edges) {
        const [ax, ay] = project(corners[i][0], corners[i][1], corners[i][2]);
        const [bx, by] = project(corners[j][0], corners[j][1], corners[j][2]);
        ctx.moveTo(ax, ay);
        ctx.lineTo(bx, by);
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
    };
  }

  private refresh = () => {
    cancelAnimationFrame(this.frame);
    if (!this.paint) return;
    if (!this.live || this.reduced.matches) return this.paint(0);
    this.zone.runOutsideAngular(() => {
      const start = performance.now();
      const tick = (now: number) => {
        if (now - this.last >= 32) {
          this.paint?.(now - start);
          this.last = now;
        }
        this.frame = requestAnimationFrame(tick);
      };
      this.frame = requestAnimationFrame(tick);
    });
  };

  ngOnDestroy(): void {
    cancelAnimationFrame(this.frame);
    this.observer?.disconnect();
    this.reduced.removeEventListener('change', this.refresh);
  }
}

/** Powtarzalny generator liczb losowych – węzły nie skaczą po zmianie rozmiaru. */
function mulberry(seed: number): () => number {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let r = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}
