import { Component, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { forkJoin } from 'rxjs';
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
    MatCardModule,
    MatIconModule,
    MatButtonToggleModule,
    MatProgressSpinnerModule,
  ],
  template: `
    <div class="calendar-wrap">
      <div class="cal-header">
        <mat-icon>calendar_month</mat-icon>
        <span>Kalendarz</span>
      </div>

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

      <div *ngIf="!loading && groups.length === 0" class="empty-state">
        <mat-icon>event_available</mat-icon>
        <p>Brak wpisów.<br>Powiedz „Notatnik, zapisz spotkanie w środę o 14:00"</p>
      </div>

      <section *ngFor="let g of groups; trackBy: trackGroup" class="day-group fade-in-up">
        <div class="day-header" [class.today]="g.key === today">
          <div class="event-date-block">
            <span class="event-day">{{ getDay(g.key) }}</span>
            <span class="event-month">{{ getMonth(g.key) }}</span>
          </div>
          <span class="day-label">{{ dayLabel(g.key) }}</span>
        </div>

        <mat-card
          *ngFor="let item of g.items; trackBy: trackItem"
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
            </div>
          </mat-card-content>
        </mat-card>
      </section>
    </div>
  `,
  styleUrls: ['./calendar-view.component.scss'],
})
export class CalendarViewComponent implements OnInit {
  groups: DayGroup[] = [];
  loading = false;
  filter: Filter = 'all';
  readonly today = this.toKey(new Date());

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
    forkJoin({
      events: this.api.getCalendar(),
      notes: this.api.getNotes('', 100),
    }).subscribe({
      next: ({ events, notes }) => {
        this.events = events;
        this.notes = this.flattenNotes(notes);
        this.rebuild();
        this.loaded = true;
        this.loading = false;
      },
      error: () => (this.loading = false),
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

    if (this.filter === 'all' || this.filter === 'event') {
      const cfg = CATEGORY_CONFIG.event;
      for (const e of this.events) {
        const key = ISO_DATE.test(e.date) ? e.date : '';
        add(key, {
          kind: 'event',
          id: e.id,
          time: e.time ?? '',
          title: e.title,
          details: [
            e.location ? `📍 ${e.location}` : '',
            e.description ?? '',
            key ? '' : `Termin: ${e.date}`,
          ].filter(Boolean),
          icon: 'event',
          color: cfg.color,
          label: 'Wydarzenie',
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
          time: n.created_at.slice(11, 16),
          title: n.content,
          details: n.enrichment ? [n.enrichment] : [],
          icon: cfg.icon,
          color: cfg.color,
          label: cfg.label,
        });
      }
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
