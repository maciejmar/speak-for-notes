import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { NotesApiService } from '../services/notes-api.service';

@Component({
  selector: 'app-delete-note',
  standalone: true,
  template: `
    <button type="button" [disabled]="busy" (click)="remove()" aria-label="Usuń notatkę">
      <svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="2" aria-hidden="true">
        <path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7" />
      </svg>{{ busy ? 'Usuwam…' : 'Usuń' }}
    </button>
    @if (failed) { <span role="alert">Nie udało się usunąć notatki. Odśwież listę.</span> }
  `,
  styles: [`
    :host { max-width: 100%; font: 13px sans-serif; }
    button { display: inline-flex; gap: 5px; padding: 0 10px; align-items: center; min-height: 44px;
      color: light-dark(#a22640, #ffafbd); background: #e3446014; border: 0; border-radius: 12px;
      cursor: pointer; font-weight: 600; }
    button:hover { background: #e3446029; }
    span { display:block; color: var(--ink); }
  `],
})
export class DeleteNoteComponent {
  @Input({required:true}) idToDelete!: string;
  @Input({required:true}) text!: string;
  @Output() removed = new EventEmitter<void>();
  private api = inject(NotesApiService);
  busy = false;
  failed = false;

  remove(): void {
    const preview = this.text.length > 120 ? this.text.slice(0, 120) + '…' : this.text;
    if (this.busy || !window.confirm(`Przenieść notatkę do kosza?\n\n„${preview}”`)) return;
    this.busy = true;
    this.failed = false;
    this.api.deleteNote(this.idToDelete).subscribe({
      next: () => this.removed.emit(),
      error: () => { this.busy = false; this.failed = true; },
    });
  }
}
