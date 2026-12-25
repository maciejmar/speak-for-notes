import { HttpClient } from '@angular/common/http';
import { Component, ElementRef, inject, ViewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

interface Model { id: string; label: string; available: boolean; }
const options = {
  correction: 'Automatyczna korekta tekstu',
  original: 'Zachowuj oryginalną transkrypcję',
  context: 'Uwzględniaj kontekst',
  recurrence: 'Rozpoznawaj cykliczne wydarzenia',
  show_cost: 'Pokazuj szacowany koszt',
  server_audio: 'Przetwarzaj dźwięk na serwerze',
};
type Settings = Record<'stt' | 'simple' | 'analysis', string> & Record<keyof typeof options, boolean>;
interface Catalog {
  stt: (Model & {usd_hour: number})[];
  llm: (Model & {input: number; output: number})[];
  settings: Settings;
}

@Component({
  selector: 'app-models',
  imports: [FormsModule],
  templateUrl: './models.component.html',
  styleUrl: './models.component.scss',
})
export class ModelsComponent {
  private http = inject(HttpClient);
  readonly price = new Intl.NumberFormat('pl-PL', {maximumFractionDigits: 6});
  readonly options = options;
  readonly keys = Object.keys(options) as (keyof typeof options)[];
  readonly roles = ['simple', 'analysis'] as const;
  catalog?: Catalog;
  open = false;
  loading = false;
  saving = false;
  status = '';

  selected = new Set<string>();
  consent = false;
  @ViewChild('approval') approval?: ElementRef<HTMLInputElement>;
  readonly limit = 5 * 1024 * 1024;
  comparing = false;
  problem = '';
  results: {id: string; text: string; ms: number; usd: number; error?: string}[] = [];
  private reader?: FileReader;

  ngOnDestroy(): void {
    this.reader?.abort();
  }

  resetComparison(): void {
    this.consent = false;
    // A file can change before Angular has rendered the previous check.
    if (this.approval) this.approval.nativeElement.checked = false;
    this.problem = '';
    this.results = [];
  }

  choose(id: string, checked: boolean): void {
    if (checked) this.selected.add(id);
    else this.selected.delete(id);
    this.resetComparison();
  }

  label(id: string): string {
    return this.catalog?.stt.find(m => m.id === id)?.label ?? id;
  }

  compare(file?: File): void {
    if (!file?.size || file.size > this.limit || !this.consent || this.comparing || this.selected.size < 2) return;
    const models = [...this.selected];
    this.resetComparison();
    this.comparing = true;
    const reader = this.reader = new FileReader();
    reader.onerror = () => {
      this.comparing = false;
      this.problem = 'Nie udało się odczytać pliku.';
    };
    reader.onload = () => {
      const data = String(reader.result).split(',')[1];
      this.http.post<{results: ModelsComponent['results']}>('/api/admin/compare', {data, models}).subscribe({
        next: response => { this.results = response.results; this.comparing = false; },
        error: () => {
          this.comparing = false;
          this.problem = 'Nie udało się uzyskać wyników. Ponowne wysłanie może wiązać się z dodatkowym kosztem.';
        },
      });
    };
    reader.readAsDataURL(file);
  }

  load(): void {
    if (this.catalog || this.loading) return;
    this.loading = true;
    this.http.get<Catalog>('/api/admin/models').subscribe({
      next: data => { this.catalog = data; this.loading = false; },
      error: () => { this.loading = false; },
    });
  }

  save(settings: Settings): void {
    if (this.saving) return;
    this.saving = true;
    this.status = '';
    this.http.put('/api/admin/models', settings).subscribe({
      next: () => { this.saving = false; this.status = 'Zapisano ustawienia.'; },
      error: () => { this.saving = false; this.status = 'Nie zapisano ustawień. Spróbuj ponownie.'; },
    });
  }
}
