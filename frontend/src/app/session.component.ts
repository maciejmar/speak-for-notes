import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, HostListener, inject, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AppComponent } from './app.component';

interface Account { id: string; email: string; is_admin: boolean; }
type Mode = 'login' | 'register' | 'activate';

@Component({
  selector: 'app-root',
  imports: [FormsModule, AppComponent],
  templateUrl: './session.component.html',
  styleUrl: './session.component.scss',
})
export class SessionComponent implements OnInit {
  private http = inject(HttpClient);
  user?: Account;
  checking = true;
  busy = false;
  error = '';
  email = '';
  password = '';
  code = '';
  mode: Mode = 'login';
  readonly labels = {login: 'Zaloguj się', register: 'Załóż konto', activate: 'Aktywuj konto'};

  ngOnInit(): void {
    this.http.get<Account>('/api/auth/me').subscribe({
      next: user => { this.user = user; this.checking = false; },
      error: e => {
        this.checking = false;
        if (e.status !== 401) this.error = 'Nie udało się sprawdzić sesji. Odśwież stronę.';
      },
    });
  }

  @HostListener('window:storage', ['$event'])
  onStorage(event: StorageEvent): void {
    if (event.key === 'notebook.session-change') window.location.reload();
  }

  @HostListener('window:pageshow', ['$event'])
  restore(event: PageTransitionEvent): void {
    if (event.persisted) window.location.reload();
  }

  private notifyTabs(): void {
    try { localStorage.setItem('notebook.session-change', String(Date.now())); } catch { /* prywatna karta */ }
  }

  switchMode(mode: Mode): void {
    this.mode = mode;
    this.error = this.password = this.code = '';
  }

  submit(): void {
    if (this.busy) return;
    this.busy = true;
    this.error = '';
    const body = {email: this.email.trim(), password: this.password,
      ...(this.mode === 'activate' ? {code: this.code.trim()} : {})};
    this.http.post<Account>(`/api/auth/${this.mode}`, body).subscribe({
      next: user => {
        this.password = this.code = '';
        this.busy = false;
        this.user = user;
        this.notifyTabs();
      },
      error: (e: HttpErrorResponse) => {
        this.busy = false;
        this.error = typeof e.error?.detail === 'string' ? e.error.detail :
          e.status === 401 ? 'Niepoprawny e-mail lub hasło.' : 'Nie udało się połączyć. Spróbuj ponownie.';
      },
    });
  }

  logout(): void {
    this.busy = true;
    this.http.post('/api/auth/logout', {}).subscribe({
      next: () => { this.user = undefined; this.notifyTabs(); window.location.reload(); },
      error: () => { this.busy = false; this.error = 'Wylogowanie nie powiodło się. Spróbuj ponownie.'; },
    });
  }
}
