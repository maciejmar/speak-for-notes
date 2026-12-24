import { bootstrapApplication } from '@angular/platform-browser';
import { SessionComponent } from './app/session.component';
import { appConfig } from './app/app.config';

bootstrapApplication(SessionComponent, appConfig).catch((err) =>
  console.error(err)
);
