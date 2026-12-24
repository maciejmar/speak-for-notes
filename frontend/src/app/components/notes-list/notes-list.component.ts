import {
  Component,
  OnInit,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import {
  CATEGORY_CONFIG,
  Note,
  NoteCategory,
  NotesResponse,
} from '../../models/notebook.models';
import { NotesApiService } from '../../services/notes-api.service';

@Component({
  selector: 'app-notes-list',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatCardModule,
    MatIconModule,
    MatButtonModule,
    MatChipsModule,
    MatInputModule,
    MatFormFieldModule,
    MatProgressSpinnerModule,
  ],
  template: `
    <div class="notes-wrap">
      <!-- Wyszukiwarka RAG -->
      <div class="search-bar">
        <mat-form-field appearance="outline" class="search-field" subscriptSizing="dynamic">
          <mat-label>Szukaj w notatkach</mat-label>
          <input matInput [(ngModel)]="searchQuery" (keyup.enter)="search()" />
          <button mat-icon-button matSuffix aria-label="Szukaj" (click)="search()"><mat-icon>search</mat-icon></button>
        </mat-form-field>
      </div>

      <!-- Filtry kategorii -->
      <mat-chip-set class="category-filters">
        <mat-chip
          *ngFor="let cat of categories"
          [class.active-chip]="selectedCategory === cat.key"
          (click)="selectCategory(cat.key)"
          [style.border-color]="cat.color"
        >
          <mat-icon>{{ cat.icon }}</mat-icon>
          {{ cat.label }}
          <span class="chip-count">{{ getCategoryCount(cat.key) }}</span>
        </mat-chip>
        <mat-chip
          [class.active-chip]="selectedCategory === ''"
          (click)="selectCategory('')"
        >
          <mat-icon>all_inclusive</mat-icon>
          Wszystkie
        </mat-chip>
      </mat-chip-set>

      <!-- Wyniki wyszukiwania RAG -->
      <div *ngIf="searchResults" class="search-results">
        <div class="section-header">
          <mat-icon>auto_awesome</mat-icon>
          <span>Wyniki dla „{{ lastQuery }}”</span>
          <button mat-icon-button (click)="clearSearch()">
            <mat-icon>close</mat-icon>
          </button>
        </div>
        <pre class="rag-results">{{ searchResults }}</pre>
      </div>

      <!-- Spinner -->
      <div class="spinner-wrap" *ngIf="loading">
        <mat-spinner diameter="36"></mat-spinner>
      </div>

      <!-- Lista notatek -->
      <div *ngIf="!loading && !searchResults">
        <div class="empty-cat" *ngIf="!visibleCategories.length">
          {{ notes ? 'Nie masz jeszcze notatek. Włącz mikrofon i powiedz „Notatnik, zapisz”.' : 'Nie udało się pobrać notatek.' }}
          <button mat-button *ngIf="!notes" (click)="loadNotes()">Spróbuj ponownie</button>
        </div>
        <div *ngFor="let cat of visibleCategories" class="category-section">
          <div class="section-header">
            <mat-icon [style.color]="getCategoryColor(cat)">{{ getCategoryIcon(cat) }}</mat-icon>
            <span>{{ getCategoryLabel(cat) }}</span>
            <span class="count-badge">{{ getNotes(cat).length }}</span>
          </div>

          <div *ngIf="getNotes(cat).length === 0" class="empty-cat">
            Brak notatek
          </div>

          <mat-card
            *ngFor="let note of getNotes(cat); trackBy: trackById"
            class="note-card fade-in-up"
          >
            <mat-card-content>
              <p class="note-content">{{ note.content }}</p>
              <p *ngIf="note.enrichment" class="note-enrichment">
                <mat-icon>lightbulb</mat-icon>{{ note.enrichment }}
              </p>
              <div class="note-footer">
                <span class="note-date">{{ note.created_at | date:'d MMM, HH:mm' }}</span>
                <span class="note-id">#{{ note.id }}</span>
              </div>
            </mat-card-content>
          </mat-card>
        </div>
      </div>
    </div>
  `,
  styleUrls: ['./notes-list.component.scss'],
})
export class NotesListComponent implements OnInit {
  notes: NotesResponse | null = null;
  selectedCategory = '';
  searchQuery = '';
  searchResults: string | null = null;
  lastQuery = '';
  loading = false;

  categories = (Object.keys(CATEGORY_CONFIG) as NoteCategory[]).map((k) => ({
    key: k,
    ...CATEGORY_CONFIG[k],
  }));

  constructor(private api: NotesApiService) {}

  ngOnInit(): void {
    this.loadNotes();
  }

  /** Pierwsze ładowanie ze spinnerem; kolejne po cichu – zmieniają się tylko różniące się karty. */
  loadNotes(): void {
    this.loading = this.notes === null;
    this.api.getNotes(this.selectedCategory).subscribe({
      next: (data) => {
        this.notes = data;
        this.loading = false;
      },
      error: () => (this.loading = false),
    });
  }

  trackById(_: number, note: Note): string {
    return `${note.id}:${note.content}`;
  }

  search(): void {
    if (!this.searchQuery.trim()) return;
    this.loading = true;
    this.lastQuery = this.searchQuery;
    this.api.searchNotes(this.searchQuery, this.selectedCategory).subscribe({
      next: (r) => {
        this.searchResults = r.results;
        this.loading = false;
      },
      error: () => (this.loading = false),
    });
  }

  clearSearch(): void {
    this.searchResults = null;
    this.searchQuery = '';
  }

  selectCategory(cat: string): void {
    this.selectedCategory = cat;
    this.clearSearch();
    this.notes = null; // inny filtr – pokaż spinner
    this.loadNotes();
  }

  get visibleCategories(): NoteCategory[] {
    if (!this.notes) return [];
    if (this.selectedCategory) return [this.selectedCategory as NoteCategory];
    return this.categories.map(cat => cat.key).filter(key => this.getNotes(key).length > 0);
  }

  getNotes(cat: NoteCategory): Note[] {
    return this.notes?.[cat] ?? [];
  }

  getCategoryCount(cat: string): number {
    return this.notes?.[cat as NoteCategory]?.length ?? 0;
  }

  getCategoryColor(cat: string): string {
    return CATEGORY_CONFIG[cat as NoteCategory]?.color ?? '#aaa';
  }

  getCategoryIcon(cat: string): string {
    return CATEGORY_CONFIG[cat as NoteCategory]?.icon ?? 'notes';
  }

  getCategoryLabel(cat: string): string {
    return CATEGORY_CONFIG[cat as NoteCategory]?.label ?? cat;
  }
}
