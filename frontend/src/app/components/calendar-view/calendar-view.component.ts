import { Component, EventEmitter, OnInit, Output, ViewChild } from '@angular/core';
import { FormsModule, NgForm } from '@angular/forms';
import { DeleteNoteComponent } from '../delete-note.component';
import { CommonModule } from '@angular/common';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { forkJoin, Subscription } from 'rxjs';
import {
  CATEGORY_CONFIG,
  CalendarEvent,
  Note,
  NoteCategory,
  NotesResponse,
} from '../../models/notebook.models';
import { NotesApiService } from '../../services/notes-api.service';

type ItemKind = 'event' | 'note';
type Filter = 'all' | 'task' | ItemKind;

interface CalendarItem {
  kind: ItemKind;
  id: string;
  time: string;
  title: string;
  details: string[];
  icon: string;
  color: string;
  label: string;
}

interface DayGroup {
  key: string; // YYYY-MM-DD albo '' (brak daty)
  items: CalendarItem[];
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

@Component({
  selector: 'app-calendar-view',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    DeleteNoteComponent,
    MatCardModule,
    MatIconModule,
    MatButtonToggleModule,
    MatProgressSpinnerModule,
  ],
  template: `
    <div class="calendar-wrap">
      <div class="cal-header" #header>
        <mat-icon>calendar_month</mat-icon>
        <span>Kalendarz</span>
      </div>
      <div class="day-controls">
        <button [attr.aria-pressed]="!selected" (click)="selectDay('')">Lista dni</button>
        <button [attr.aria-pressed]="!!selected" (click)="selectDay(selected || today)">Dzień</button>
        <button (click)="selectDay(today)">Dziś</button>
      </div>
      <div class="day-controls" *ngIf="selected">
        <button aria-label="Poprzedni dzień" (click)="step(-1)">‹</button>
        <input aria-label="Wybierz dzień" type="date" [value]="selected" #picker (change)="selectDay(picker.value || today)">
        <button aria-label="Następny dzień" (click)="step(1)">›</button>
      </div>

      <button class="primary" (click)="openForm(editor)">＋ Dodaj wydarzenie</button>
      <dialog #editor aria-labelledby="event-heading" (cancel)="saving && $event.preventDefault()">
        <form (ngSubmit)="saveEvent(editor)">
          <h2 id="event-heading">Nowe wydarzenie</h2>
          <fieldset [disabled]="saving">
            <label>Tytuł<input autofocus name="title" required maxlength="250" [(ngModel)]="draft.title"></label>
            <label>Data<input name="date" type="date" required [(ngModel)]="draft.date"></label>
            <label>Godzina (opcjonalnie)<input name="time" type="time" [(ngModel)]="draft.time"></label>
            <label>Miejsce (opcjonalnie)<input name="location" maxlength="250" [(ngModel)]="draft.location"></label>
            <label>Opis (opcjonalnie)<textarea name="description" rows="2" maxlength="2000" [(ngModel)]="draft.description"></textarea></label>
            @if (error) { <span role="alert">{{ error }}</span> }
            <div class="actions">
              <button type="button" (click)="editor.close()">Anuluj</button>
              <button class="primary" type="submit" [disabled]="!draft.title.trim() || !draft.date || saving">{{ saving ? 'Zapisuję…' : 'Zapisz' }}</button>
            </div>
          </fieldset>
        </form>
      </dialog>
      @if (confirmation) { <span role="status">{{ confirmation }}</span> }
      <mat-button-toggle-group
        class="cal-filter"
        aria-label="Filtr kalendarza"
        [value]="filter"
        (change)="setFilter($event.value)"
      >
        <mat-button-toggle value="all">Wszystko</mat-button-toggle>
        <mat-button-toggle value="event">Wydarzenia</mat-button-toggle>
        <mat-button-toggle value="task">Zadania</mat-button-toggle>
        <mat-button-toggle value="note">Notatki</mat-button-toggle>
      </mat-button-toggle-group>

      <div *ngIf="loading" class="spinner-wrap">
        <mat-spinner diameter="36"></mat-spinner>
      </div>

      <p *ngIf="failed" role="alert">Nie udało się wczytać kalendarza. <button (click)="load()">Ponów</button></p>
      <div *ngIf="!selected && !failed && !loading && groups.length === 0" class="empty-state">
        <mat-icon>event_available</mat-icon>
        <p>Brak wpisów.<br>Powiedz „Notatnik, zapisz spotkanie w środę o 14:00"</p>
      </div>

      @if (selected && !loading && !failed) {
        <strong aria-live="polite">{{ dayLabel(selected) }} · Wpisy: {{ count }}</strong>
        @if (untimed.length) {
          <section class="untimed"><strong>Bez godziny</strong>
            <ng-container *ngTemplateOutlet="cards; context: {$implicit: untimed}"></ng-container>
          </section>
        }
        <div class="timeline">
          @for (hour of hours; track hour.key) {
            <div class="hour-row" [class.busy]="hour.items.length">
              <button class="slot" [attr.aria-label]="'Dodaj o ' + hour.key + ':00'" (click)="openForm(editor, hour.key + ':00')">
                <time>{{ hour.key }}:00</time> ＋
              </button>
              <div><ng-container *ngTemplateOutlet="cards; context: {$implicit: hour.items}"></ng-container></div>
            </div>
          }
        </div>
      }
      <section *ngFor="let g of groups; trackBy: trackGroup" class="day-group fade-in-up">
        <button class="day-header" [disabled]="!g.key" [class.today]="g.key === today"
                (click)="selectDay(g.key); header.scrollIntoView({block:'start'})">
          <div class="event-date-block">
            <span class="event-day">{{ getDay(g.key) }}</span>
            <span class="event-month">{{ getMonth(g.key) }}</span>
          </div>
          <span class="day-label">{{ dayLabel(g.key) }}</span>
          <span *ngIf="g.key" class="open-day">Godziny ›</span>
        </button>
        <ng-container *ngTemplateOutlet="cards; context: {$implicit: g.items}"></ng-container>
      </section>

      <ng-template #cards let-items>
        <mat-card
          *ngFor="let item of items; trackBy: trackItem"
          class="event-card fade-in-up"
          [style.border-left-color]="item.color"
        >
          <mat-card-content>
            <div class="item-top">
              <mat-icon class="item-icon" [style.color]="item.color">{{ item.icon }}</mat-icon>
              <span class="item-label" [style.color]="item.color">{{ item.label }}</span>
              <span class="item-time" *ngIf="item.time">
                <mat-icon>schedule</mat-icon>{{ item.time }}
              </span>
            </div>
            <p class="event-title">{{ item.title }}</p>
            <p class="event-desc" *ngFor="let d of item.details">{{ d }}</p>
            <div class="event-footer">
              <span>#{{ item.id }}</span>
              @if (item.kind === 'note') {
                <app-delete-note [idToDelete]="item.id" [text]="item.title" (removed)="deleted.emit()" />
              }
            </div>
          </mat-card-content>
        </mat-card>
      </ng-template>
    </div>
  `,
  styleUrls: ['./calendar-view.component.scss'],
})
export class CalendarViewComponent implements OnInit {
  @Output() deleted = new EventEmitter<void>();
  @ViewChild(NgForm) private eventForm!: NgForm;
  draft = {title: '', date: '', time: '', location: '', description: ''};
  saving = false;
  error = '';
  confirmation = '';

  openForm(editor: HTMLDialogElement, time = ''): void {
    this.error = this.confirmation = '';
    this.draft = {title: '', date: this.selected || this.today, time, location: '', description: ''};
    this.eventForm.resetForm(this.draft);
    editor.showModal();
  }

  saveEvent(editor: HTMLDialogElement): void {
    const day = this.draft.date;
    if (this.saving || !this.draft.title.trim() || !day) return;
    this.saving = true;
    this.error = '';
    this.api.addEvent({...this.draft, time: this.draft.time || ''}).subscribe({
      next: () => {
        this.saving = false;
        editor.close();
        this.filter = 'all';
        if (this.selected === day) this.load();
        else this.selectDay(day);
        this.confirmation = `Zapisano wydarzenie: ${day} ${this.draft.time || ''}`;
      },
      error: err => {
        this.saving = false;
        this.error = err.status === 422 ? 'Sprawdź tytuł, datę i godzinę.' : 'Nie potwierdzono zapisu. Sprawdź kalendarz przed ponowieniem.';
      },
    });
  }
  groups: DayGroup[] = [];
  loading = false;
  filter: Filter = 'all';
  get today(): string { return this.toKey(new Date()); }
  selected = '';
  failed = false;
  hours: DayGroup[] = [];
  untimed: CalendarItem[] = [];
  count = 0;
  private request?: Subscription;

  selectDay(key: string): void {
    if (key === this.selected || (key && !ISO_DATE.test(key))) return;
    this.selected = key;
    this.confirmation = '';
    this.events = [];
    this.notes = [];
    this.groups = [];
    this.loaded = false;
    this.load();
  }

  step(delta: number): void {
    const date = this.parseKey(this.selected)!;
    date.setDate(date.getDate() + delta);
    this.selectDay(this.toKey(date));
  }

  private events: CalendarEvent[] = [];
  private notes: Note[] = [];

  constructor(private api: NotesApiService) {}

  ngOnInit(): void {
    this.load();
  }

  private loaded = false;

  /** Wywoływane też z AppComponent po zmianie danych – kolejne ładowania bez spinnera. */
  load(): void {
    this.loading = !this.loaded;
    this.request?.unsubscribe();
    this.failed = false;
    this.request = forkJoin({
      events: this.api.getCalendar(this.selected, this.selected),
      notes: this.api.getNotes('', 100, this.selected),
    }).subscribe({
      next: ({ events, notes }) => {
        this.events = events;
        this.notes = this.flattenNotes(notes);
        this.rebuild();
        this.loaded = true;
        this.loading = false;
      },
      error: () => { this.failed = true; this.loading = false; },
    });
  }

  trackGroup(_: number, g: DayGroup): string {
    return g.key;
  }

  trackItem(_: number, item: CalendarItem): string {
    // Treść w kluczu – po poprawce notatki karta zostanie przerysowana
    return `${item.kind}:${item.id}:${item.title}:${item.label}:${item.time}`;
  }

  setFilter(f: Filter): void {
    this.filter = f;
    this.rebuild();
  }

  private flattenNotes(res: NotesResponse): Note[] {
    return (Object.keys(res) as NoteCategory[]).flatMap((cat) =>
      (res[cat] ?? []).map((n) => ({ ...n, category: n.category ?? cat }))
    );
  }

  private rebuild(): void {
    const byDay = new Map<string, CalendarItem[]>();
    const add = (key: string, item: CalendarItem) => {
      if (!byDay.has(key)) byDay.set(key, []);
      byDay.get(key)!.push(item);
    };

    if (this.filter !== 'note') {
      for (const e of this.events) {
        const category = e.is_task ? 'task' : 'event';
        if (this.filter !== 'all' && this.filter !== category) continue;
        const cfg = CATEGORY_CONFIG[category];
        const key = ISO_DATE.test(e.date) ? e.date : '';
        add(key, {
          kind: 'event',
          id: e.id,
          time: (e.time ?? '').replace(/^(\d)[:.]/, '0$1:').replace('.', ':'),
          title: e.title,
          details: [
            e.location ? `📍 ${e.location}` : '',
            e.description ?? '',
            key ? '' : `Termin: ${e.date}`,
          ].filter(Boolean),
          icon: cfg.icon,
          color: cfg.color,
          label: e.is_task ? 'Zadanie' : 'Wydarzenie',
        });
      }
    }

    if (this.filter !== 'event') {
      for (const n of this.notes) {
        if (this.filter === 'task' && n.category !== 'task') continue;
        // created_at to lokalny czas serwera bez strefy – bierzemy datę i godzinę
        // wprost z napisu, żeby przeglądarka nie przesuwała dnia.
        const key = n.created_at.slice(0, 10);
        const cfg = CATEGORY_CONFIG[n.category] ?? CATEGORY_CONFIG.general;
        add(ISO_DATE.test(key) ? key : '', {
          kind: 'note',
          id: n.id,
          time: n.category === 'task' ? '' : n.created_at.slice(11, 16),
          title: n.content,
          details: [n.category === 'task' ? 'Bez terminu · dzień zapisu' : '', n.enrichment || ''].filter(Boolean),
          icon: cfg.icon,
          color: cfg.color,
          label: cfg.label,
        });
      }
    }

    if (this.selected) {
      const entries = byDay.get(this.selected) ?? [];
      this.count = entries.length;
      this.untimed = [];
      this.hours = Array.from({length: 24}, (_, h) => ({key: String(h).padStart(2, '0'), items: []}));
      for (const item of entries.sort((a,b) => a.time.localeCompare(b.time))) {
        if (/^([01]\d|2[0-3]):[0-5]\d/.test(item.time)) this.hours[Number(item.time.slice(0, 2))].items.push(item);
        else this.untimed.push(item);
      }
      return;
    }
    // Najnowsze dni na górze; „bez daty" na końcu. W obrębie dnia – wg godziny.
    this.groups = [...byDay.entries()]
      .map(([key, items]) => ({
        key,
        items: items.sort((a, b) => (a.time || '99').localeCompare(b.time || '99')),
      }))
      .sort((a, b) => {
        if (!a.key) return 1;
        if (!b.key) return -1;
        return b.key.localeCompare(a.key);
      });
  }

  private toKey(d: Date): string {
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${d.getFullYear()}-${m}-${day}`;
  }

  private parseKey(key: string): Date | null {
    if (!ISO_DATE.test(key)) return null;
    const [y, m, d] = key.split('-').map(Number);
    return new Date(y, m - 1, d);
  }

  getDay(key: string): string {
    const d = this.parseKey(key);
    return d ? String(d.getDate()).padStart(2, '0') : '?';
  }

  getMonth(key: string): string {
    const d = this.parseKey(key);
    return d ? d.toLocaleString('pl', { month: 'short' }).toUpperCase() : '';
  }

  dayLabel(key: string): string {
    const d = this.parseKey(key);
    if (!d) return 'Bez konkretnej daty';
    const diff = Math.round((d.getTime() - this.parseKey(this.today)!.getTime()) / 86_400_000);
    const weekday = d.toLocaleString('pl', { weekday: 'long' });
    if (diff === 0) return `Dziś · ${weekday}`;
    if (diff === -1) return `Wczoraj · ${weekday}`;
    if (diff === 1) return `Jutro · ${weekday}`;
    return `${weekday}, ${d.getFullYear()}`;
  }
}
