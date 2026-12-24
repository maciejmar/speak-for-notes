import {
  Component,
  ElementRef,
  input,
  OnDestroy,
  OnInit,
  ViewChild,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatTabsModule } from '@angular/material/tabs';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatButtonModule } from '@angular/material/button';
import { Subscription } from 'rxjs';

import { VoiceRecorderComponent } from './components/voice-recorder/voice-recorder.component';
import {
  ConversationComponent,
  ConversationEntry,
} from './components/conversation/conversation.component';
import { NotesListComponent } from './components/notes-list/notes-list.component';
import { CalendarViewComponent } from './components/calendar-view/calendar-view.component';
import { CostViewComponent } from './components/cost-view/cost-view.component';
import { AdminComponent } from './components/admin/admin.component';
import { PwaBannerComponent } from './components/pwa-banner/pwa-banner.component';
import { AudioPlayerService } from './services/audio-player.service';
import { NavView, VoiceService } from './services/voice.service';
import { WebSocketService } from './services/websocket.service';
import { AppStatus, WsResult } from './models/notebook.models';

@Component({
  selector: 'app-notebook',
  standalone: true,
  imports: [
    CommonModule,
    MatTabsModule,
    MatIconModule,
    MatSnackBarModule,
    MatButtonModule,
    VoiceRecorderComponent,
    ConversationComponent,
    NotesListComponent,
    CalendarViewComponent,
    CostViewComponent,
    AdminComponent,
    PwaBannerComponent,
  ],
  template: `
    <!-- PWA: baner instalacji i aktualizacji -->
    <app-pwa-banner></app-pwa-banner>

    <div class="app-shell">
      <header class="masthead">
        <div class="mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>
        <h1>Notatnik<span> głosowy</span></h1>
        <span class="connection" [class.online]="connected">{{ connected ? 'Połączono' : 'Łączenie…' }}</span>
        <button mat-icon-button type="button" class="wake" (click)="toggleWake()"
          [attr.aria-pressed]="!!screenLock" [attr.aria-label]="wakeLabel" [title]="wakeLabel">
          <mat-icon>{{ screenLock ? 'lock_clock' : 'timer_off' }}</mat-icon>
        </button>
        <button mat-icon-button type="button" class="theme-toggle" (click)="toggleTheme()"
          [attr.aria-label]="dark ? 'Włącz tryb jasny' : 'Włącz tryb ciemny'"
          [title]="dark ? 'Włącz tryb jasny' : 'Włącz tryb ciemny'">
          <mat-icon>{{ dark ? 'light_mode' : 'dark_mode' }}</mat-icon>
        </button>
      </header>
      <app-voice-recorder #recorder [stage]="processingMsg"></app-voice-recorder>
      <section class="processing" role="status" *ngIf="preview">
        <p>{{ preview }}</p>
      </section>
      <div class="workspace">
        <div class="conversation-panel">
          <div class="panel-header">
            <mat-icon>forum</mat-icon>
            <span>Rozmowa</span>
            <button
              mat-icon-button
              (click)="resetConversation()"
              aria-label="Resetuj rozmowę" title="Resetuj rozmowę"
              [disabled]="status === 'processing' || !entries.length"
              style="margin-left:auto"
            >
              <mat-icon>refresh</mat-icon>
            </button>
          </div>
          <app-conversation *ngIf="entries.length" [entries]="entries"></app-conversation>
          <p class="hint" *ngIf="!entries.length">Po włączeniu mikrofonu powiedz:</p>
          <div *ngIf="!entries.length" class="examples">
            <p><b>„Notatnik, zapisz”</b>Spotkanie w piątek o 12:00.</p>
            <p><b>„Notatnik, powiedz”</b>Co mam w kalendarzu?</p>
          </div>
          <details *ngIf="latency">
            <summary>Do wyświetlenia odpowiedzi · {{ latency.total }} s</summary>
            <p>Transkrypcja: {{ latency.audio }} s<br>Analiza i operacje: {{ latency.work }} s<br>Lektor: {{ latency.speech }}<br>Przesył i pozostałe: {{ latency.rest }} s</p>
          </details>
        </div>
        <div class="side-panel" #viewPanel>
          <mat-tab-group
          [(selectedIndex)]="activeTab"
          mat-stretch-tabs="true"
          animationDuration="200ms"
          class="side-tabs"
        >
          <mat-tab>
            <ng-template mat-tab-label>
              <mat-icon>notes</mat-icon>
              <span class="tab-label">Notatki</span>
            </ng-template>
            <app-notes-list #notesList></app-notes-list>
          </mat-tab>

          <mat-tab>
            <ng-template mat-tab-label>
              <mat-icon>calendar_month</mat-icon>
              <span class="tab-label">Kalendarz</span>
            </ng-template>
            <app-calendar-view #calendarView></app-calendar-view>
          </mat-tab>

          <mat-tab>
            <ng-template mat-tab-label>
              <mat-icon>payments</mat-icon>
              <span class="tab-label">Koszty</span>
            </ng-template>
            <app-cost-view #costView></app-cost-view>
          </mat-tab>
          @if (isAdmin()) {
            <mat-tab>
              <ng-template mat-tab-label>
                <mat-icon>manage_accounts</mat-icon>
                <span class="tab-label">Admin</span>
              </ng-template>
              <ng-template matTabContent><app-admin /></ng-template>
            </mat-tab>
          }
        </mat-tab-group>
        </div>
      </div>
    </div>
  `,
  styleUrls: ['./app.component.scss'],
})
export class AppComponent implements OnInit, OnDestroy {
  readonly isAdmin = input(false);
  @ViewChild('viewPanel') viewPanel!: ElementRef<HTMLElement>;
  private scrollFrame = 0;
  @ViewChild('recorder') recorderRef!: VoiceRecorderComponent;
  @ViewChild('notesList') notesListRef!: NotesListComponent;
  @ViewChild('calendarView') calendarRef!: CalendarViewComponent;
  @ViewChild('costView') costRef!: CostViewComponent;

  entries: ConversationEntry[] = [];
  connected = false;
  preview = '';
  latency?: { total: string; audio: string; work: string; speech: string; rest: string };
  private started = 0;
  status: AppStatus = 'idle';
  processingMsg = 'Przetwarzam...';
  activeTab = 0; // 0 – notatki, 1 – kalendarz, 2 – koszty

  private subs = new Subscription();
  private processingTimeout: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private ws: WebSocketService,
    private voice: VoiceService,
    private audioPlayer: AudioPlayerService,
    private snack: MatSnackBar
  ) {}

  dark = document.documentElement.classList.contains('dark');

  toggleTheme(): void {
    this.dark = document.documentElement.classList.toggle('dark');
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', this.dark ? '#101233' : '#222669');
    try { localStorage.setItem('notebook.theme', this.dark ? 'dark' : 'light'); } catch { /* Tylko ta sesja */ }
  }

  screenLock?: WakeLockSentinel;
  private keepAwake = true;
  private requestingLock = false;

  get wakeLabel(): string {
    return this.screenLock ? 'Zezwól na wygaszenie ekranu' : 'Nie wygaszaj ekranu';
  }

  toggleWake(): void {
    this.keepAwake = !this.screenLock;
    void this.syncWake(true);
  }

  private visibilityChanged = () => void this.syncWake();

  private async syncWake(notify = false): Promise<void> {
    if (!this.keepAwake || document.visibilityState !== 'visible') {
      const lock = this.screenLock;
      this.screenLock = undefined;
      await lock?.release();
      if (notify) this.snack.open('Ekran może się wygasić.', '', { duration: 2500 });
      return;
    }
    if (this.screenLock || this.requestingLock) return;
    this.requestingLock = true;
    try {
      if (!navigator.wakeLock) throw new Error('Wake Lock unavailable');
      const lock = await navigator.wakeLock.request('screen');
      if (!this.keepAwake || document.visibilityState !== 'visible') {
        await lock.release();
        return;
      }
      this.screenLock = lock;
      lock.addEventListener('release', () => {
        if (this.screenLock === lock) this.screenLock = undefined;
      }, { once: true });
      if (notify) this.snack.open('Ekran pozostanie włączony.', '', { duration: 2500 });
    } catch {
      if (notify) this.snack.open('Przeglądarka lub system nie pozwala podtrzymać ekranu.', 'OK');
    } finally {
      this.requestingLock = false;
    }
  }

  ngOnInit(): void {
    document.addEventListener('visibilitychange', this.visibilityChanged);
    void this.syncWake();
    this.ws.connect();

    // Aktualizuj status połączenia w komponencie rekordera
    this.subs.add(
      this.ws.isConnected$.subscribe((c) => {
        this.connected = c;
        if (!c) {
          // Odpowiedź na wysłane nagranie już nie przyjdzie – nie blokuj nasłuchiwania
          if (this.status === 'processing' || this.status === 'responding') this.finishProcessing();
        }
      })
    );

    // Obsługuj wiadomości z WebSocket
    this.subs.add(
      this.ws.messages.subscribe((msg) => this.handleWsMessage(msg))
    );

    // Nawigacja głosowa wykonywana od razu („Notatnik, pokaż kalendarz”)
    this.subs.add(this.voice.navigate.subscribe((view) => this.openView(view)));
    this.subs.add(this.voice.noteSearch.subscribe(query => {
      this.notesListRef.searchAll(query);
    }));

    // Obsługuj zdarzenia głosowe
    this.subs.add(
      this.voice.voiceEvent.subscribe(async ({ wakeWord, audioBlob, text }) => {
        this.started = performance.now();
        this.setStatus('processing', text ? 'Analizuję polecenie…' : 'Wysyłam nagranie…');
        // Zabezpieczenie: backend ma limit 60 s – po 90 s bez odpowiedzi odblokuj UI
        this.clearProcessingTimeout();
        this.processingTimeout = setTimeout(() => {
          this.snack.open('Brak odpowiedzi serwera.', 'OK', { duration: 4000 });
          this.finishProcessing();
        }, 90_000);
        try {
          if (text) this.ws.sendText(text, wakeWord, this.recorderRef.speak);
          else if (audioBlob) await this.ws.sendAudio(audioBlob, wakeWord, this.recorderRef.speak);
        } catch {
          this.snack.open('Błąd wysyłania audio.', 'OK', { duration: 3000 });
          this.finishProcessing();
        }
      })
    );
  }

  private handleWsMessage(msg: WsResult): void {
    if (msg.type === 'status') {
      if (msg.transcription && this.status === 'processing') this.preview = msg.transcription;
      this.processingMsg = msg.message ?? 'Przetwarzam...';
      return;
    }

    if (msg.type === 'error') {
      this.snack.open(msg.message ?? 'Błąd serwera', 'OK', { duration: 4000 });
      this.finishProcessing();
      return;
    }

    if (msg.type === 'speech') {
      if (this.status !== 'responding') return;
      if (this.latency) this.latency.speech = this.seconds(msg.timings?.['text_to_speech'] ?? 0) + ' s';
      this.playOrResume(msg);
      return;
    }

    if (msg.type === 'result') {
      if (msg.intent === 'save_note' && msg.saved_id && !msg.error) {
        this.snack.open('Zapisano notatkę', undefined, { duration: 1800 });
      }
      if (msg.timings) {
        const total = performance.now() - this.started;
        const audio = msg.timings['transcribe_audio'] ?? 0;
        const speech = msg.timings['text_to_speech'] ?? 0;
        const server = Object.values(msg.timings).reduce((a, b) => a + b, 0);
        this.latency = { total: this.seconds(total), audio: this.seconds(audio), work: this.seconds(server - audio - speech),
          speech: msg.audio_pending ? 'w toku' : this.seconds(speech) + ' s', rest: this.seconds(total - server) };
      }
      this.entries = [
        ...this.entries,
        { timestamp: new Date(), result: msg },
      ];

      // Odśwież tylko te widoki, w których zmieniły się dane (bez przeładowania strony)
      this.refreshViews(msg.changed ?? []);

      // Agent może przełączyć zakładkę („pokaż mi kalendarz”)
      if (msg.open_view) this.openView(msg.open_view);
      if (msg.open_view === 'notes' && msg.search_query != null) {
        this.notesListRef.searchAll(msg.search_query);
      }

      this.clearProcessingTimeout();
      if (msg.audio_pending) {
        this.setStatus('responding');
        this.processingTimeout = setTimeout(() => this.playOrResume(msg), 20_000);
        return;
      }
      this.playOrResume(msg);
    }
  }

  private seconds(ms: number): string {
    return (Math.max(0, ms) / 1000).toFixed(2).replace('.', ',');
  }

  private playOrResume(msg: WsResult): void {
    this.clearProcessingTimeout();
    this.setStatus('idle');
    // Nie nagrywaj lektora jako następnego polecenia.
    const next = () => msg.awaiting_reply ? this.voice.listenForReply() : this.voice.resume();
    if (msg.audio) void this.audioPlayer.playBase64(msg.audio).then(next);
    else next();
  }

  private openView(view: NavView): void {
    const tabs: Record<NavView, number> = { notes: 0, calendar: 1, costs: 2 };
    if (!(view in tabs)) return;
    this.activeTab = tabs[view];
    // Przewiń również wtedy, gdy żądana zakładka już była aktywna.
    cancelAnimationFrame(this.scrollFrame);
    this.scrollFrame = requestAnimationFrame(() => {
      const panel = this.viewPanel.nativeElement;
      panel.classList.add('voice-target');
      panel.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
  }

  private refreshViews(changed: string[]): void {
    if (changed.includes('notes')) this.notesListRef?.loadNotes();
    if (changed.includes('calendar')) this.calendarRef?.load();
    if (changed.includes('costs')) this.costRef?.loadCosts();
  }

  /** Zakończ przetwarzanie bez wyniku (błąd, rozłączenie, timeout). */
  private finishProcessing(): void {
    this.clearProcessingTimeout();
    this.setStatus('idle');
    this.voice.resume();
  }

  private clearProcessingTimeout(): void {
    if (this.processingTimeout) {
      clearTimeout(this.processingTimeout);
      this.processingTimeout = null;
    }
  }

  resetConversation(): void {
    this.ws.resetConversation();
    this.latency = undefined;
    this.entries = [];
  }

  setStatus(s: AppStatus, msg = 'Przetwarzam...'): void {
    this.preview = '';
    this.status = s;
    this.processingMsg = msg;
    this.recorderRef?.setStatus(s);
  }

  ngOnDestroy(): void {
    cancelAnimationFrame(this.scrollFrame);
    document.removeEventListener('visibilitychange', this.visibilityChanged);
    this.keepAwake = false;
    void this.syncWake();
    this.clearProcessingTimeout();
    this.audioPlayer.stop();
    this.subs.unsubscribe();
    this.ws.disconnect();
  }
}
