import { HttpClient } from '@angular/common/http';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ModelsComponent } from './models.component';
import { CostSummary } from '../../models/notebook.models';

interface AdminUser {
  id: string;
  email: string;
  is_admin: boolean;
  billing: {
    price_grosz: number;
    paid_grosz: number;
    balance_grosz: number;
    period_start: string | null;
    period_end: string | null;
  };
  costs: Pick<CostSummary, 'total_cost_usd' | 'total_calls' | 'total_input_tokens' | 'total_output_tokens'>;
}

function grosz(value: string): number | null {
  const match = /^(\d+)(?:[,.](\d{1,2}))?$/.exec(value.trim());
  if (!match) return null;
  const amount = Number(match[1] + (match[2] ?? '').padEnd(2, '0'));
  return Number.isSafeInteger(amount) ? amount : null;
}

@Component({
  selector: 'app-admin',
  imports: [FormsModule, ModelsComponent],
  templateUrl: './admin.component.html',
  styleUrl: './admin.component.scss',
})
export class AdminComponent implements OnInit {
  private http = inject(HttpClient);
  readonly usd = new Intl.NumberFormat('pl-PL', {minimumFractionDigits: 4, maximumFractionDigits: 6});
  users: AdminUser[] = [];
  loading = false;
  saving = false;
  loadError = false;
  error = '';
  editing?: AdminUser;
  draft = {price: '', paid: '', start: '', end: ''};

  ngOnInit(): void { this.load(); }

  pln(amount: number): string { return (Math.abs(amount) / 100).toFixed(2).replace('.', ','); }

  load(): void {
    this.loading = true;
    this.loadError = false;
    this.http.get<AdminUser[]>('/api/admin/users').subscribe({
      next: users => { this.users = users; this.loading = false; },
      error: () => { this.users = []; this.loading = false; this.loadError = true; },
    });
  }

  edit(user: AdminUser): void {
    this.editing = user;
    this.error = '';
    const b = user.billing;
    this.draft = {price: this.pln(b.price_grosz), paid: this.pln(b.paid_grosz),
      start: b.period_start ?? '', end: b.period_end ?? ''};
  }

  save(): void {
    if (!this.editing || this.saving) return;
    const {price, paid, start, end} = this.draft;
    const price_grosz = grosz(price);
    const paid_grosz = grosz(paid);
    if (price_grosz === null || paid_grosz === null) {
      this.error = 'Podaj nieujemne kwoty z dokładnością do grosza, np. 19,90.';
      return;
    }
    if (!start || !end || start > end) {
      this.error = 'Sprawdź daty początku i końca okresu.';
      return;
    }
    this.error = '';
    this.saving = true;
    this.http.put(`/api/admin/users/${encodeURIComponent(this.editing.id)}/billing`, {
      price_grosz, paid_grosz, period_start: start, period_end: end,
    }).subscribe({
      next: () => { this.saving = false; this.editing = undefined; this.load(); },
      error: () => { this.saving = false; this.error = 'Nie zapisano zmian. Sprawdź dane i spróbuj ponownie.'; },
    });
  }
}
