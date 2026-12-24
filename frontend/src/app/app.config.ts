import { HttpInterceptorFn, provideHttpClient, withInterceptors } from '@angular/common/http';
import { tap } from 'rxjs';
import { ApplicationConfig, isDevMode, provideZoneChangeDetection } from '@angular/core';
import { provideAnimationsAsync } from '@angular/platform-browser/animations/async';
import { provideRouter } from '@angular/router';
import { provideServiceWorker } from '@angular/service-worker';
import { routes } from './app.routes';

const privateApi: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith('/api/')) return next(req);
  return next(req.clone({setHeaders: {'ngsw-bypass': 'true'}})).pipe(tap({
    error: e => {
      if (e.status === 401 && !req.url.startsWith('/api/auth/')) window.location.reload();
    },
  }));
};

export const appConfig: ApplicationConfig = {
  providers: [
    provideZoneChangeDetection({ eventCoalescing: true }),
    provideRouter(routes),
    provideAnimationsAsync(),
    provideHttpClient(withInterceptors([privateApi])),
    provideServiceWorker('ngsw-worker.js', {
      // SW aktywny tylko w production build (ng build)
      // W dev (ng serve) jest wyłączony – nie przeszkadza w developmencie
      enabled: !isDevMode(),
      registrationStrategy: 'registerWhenStable:30000',
    }),
  ],
};
