import { AfterViewInit, Directive, ElementRef, Input, NgZone, OnDestroy } from '@angular/core';

@Directive({ selector: 'canvas[dotWave]', standalone: true })
export class DotWaveDirective implements AfterViewInit, OnDestroy {
  private readonly reduced = matchMedia('(prefers-reduced-motion: reduce)');
  private observer?: ResizeObserver;
  private live = false;
  private frame = 0;
  private last = 0;
  private paint?: (time: number) => void;

  constructor(private element: ElementRef<HTMLCanvasElement>, private zone: NgZone) {}

  @Input() set dotWave(active: boolean) {
    this.live = active;
    this.refresh();
  }

  ngAfterViewInit(): void {
    const canvas = this.element.nativeElement;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    this.zone.runOutsideAngular(() => {
      this.observer = new ResizeObserver(([entry]) => {
        const { width, height } = entry.contentRect;
        const scale = Math.min(devicePixelRatio, 2);
        canvas.width = Math.round(width * scale);
        canvas.height = Math.round(height * scale);
        ctx.scale(scale, scale);
        const pitch = width < 600 ? 12 : 15;
        const colors = ['#d4aca2', '#f39d9f', '#fa7923', '#fff1de'];
        this.paint = time => {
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
        };
        this.refresh();
      });
      this.observer.observe(canvas);
      this.reduced.addEventListener('change', this.refresh);
    });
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
