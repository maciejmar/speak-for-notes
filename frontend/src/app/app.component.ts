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
import { VoiceService } from './services/voice.service';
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
        <span class="connection" [class.online]="connected">{{ connected ? 'Połączono' : 'Tryb HTTPS' }}</span>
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
      <section class="processing heard" role="status" *ngIf="preview || feedback">
        <p *ngIf="preview"><b>Usłyszałem:</b> {{ preview }}</p>
        <p *ngIf="feedback">{{ feedback }}</p>
        <small *ngIf="turnCost != null">Szacunkowy koszt mowy i analizy: {{ turnCost.toFixed(6) }} USD</small>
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
            <p><b>„Notatnik, otwórz kalendarz”</b>na zakładce Wydarzenia</p>
            <p><b>„Notatnik, pokaż”</b>notatki z kategorii Myśli</p>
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
            <app-notes-list #notesList (deleted)="noteDeleted()"></app-notes-list>
          </mat-tab>

          <mat-tab>
            <ng-template mat-tab-label>
              <mat-icon>calendar_month</mat-icon>
              <span class="tab-label">Kalendarz</span>
            </ng-template>
            <app-calendar-view #calendarView (deleted)="noteDeleted()"></app-calendar-view>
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
  readonly account = input.required<string>();
  @ViewChild('viewPanel') viewPanel!: ElementRef<HTMLElement>;
  private scrollFrame = 0;
  @ViewChild('recorder') recorderRef!: VoiceRecorderComponent;
  @ViewChild('recorder', { read: ElementRef }) recorderElement!: ElementRef<HTMLElement>;
  @ViewChild('notesList') notesListRef!: NotesListComponent;
  @ViewChild('calendarView') calendarRef!: CalendarViewComponent;
  @ViewChild(AdminComponent) adminRef?: AdminComponent;
  @ViewChild('costView') costRef!: CostViewComponent;

  entries: ConversationEntry[] = [];
  connected = false;
  preview = '';
  feedback = '';
  turnCost?: number | null;
  private speechText = '';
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
    this.ws.connect(this.account());

    // Aktualizuj status połączenia w komponencie rekordera
    this.subs.add(
      this.ws.isConnected$.subscribe((c) => {
        this.connected = c;
        if (!c) {
          // Odpowiedź na wysłane nagranie już nie przyjdzie – nie blokuj nasłuchiwania
          if (this.status === 'processing' && !this.ws.usingHttp) {
            this.feedback = 'Utracono połączenie. Nie mam potwierdzenia wykonania polecenia.';
            this.finishProcessing();
          }
        }
      })
    );

    // Obsługuj wiadomości z WebSocket
    this.subs.add(
      this.ws.messages.subscribe((msg) => this.handleWsMessage(msg))
    );


    this.subs.add(this.voice.isRecording.subscribe(recording => {
      if (recording) this.showRecorder();
    }));
    this.subs.add(this.voice.captureError.subscribe(message => {
      this.preview = '';
      this.feedback = message;
    }));

    // Obsługuj zdarzenia głosowe
    this.subs.add(
      this.voice.voiceEvent.subscribe(async ({ wakeWord, audioBlob, text }) => {
        this.started = performance.now();
        this.turnCost = null;
        if (text) this.showRecorder();
        this.preview = text || '';
        this.feedback = this.speechText = '';
        this.setStatus('processing', text ? 'Analizuję polecenie…' : 'Wysyłam nagranie…');
        // Zabezpieczenie: backend ma limit 60 s – po 90 s bez odpowiedzi odblokuj UI
        this.clearProcessingTimeout();
        this.processingTimeout = setTimeout(() => {
          this.feedback = 'Brak odpowiedzi serwera. Nie mam potwierdzenia wykonania polecenia.';
          this.finishProcessing();
        }, 90_000);
        try {
          if (text) await this.ws.sendText(text, wakeWord, this.recorderRef.speak);
          else if (audioBlob) await this.ws.sendAudio(audioBlob, wakeWord, this.recorderRef.speak);
        } catch {
          this.feedback = 'Nie wysłałem polecenia. Sprawdź połączenie.';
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
      this.turnCost = msg.cost_usd;
      this.preview = msg.transcription || this.preview;
      this.feedback = msg.message || 'Błąd serwera';
      this.speechText = this.preview ? `Rozumiem: ${this.preview}. ${this.feedback}` : this.feedback;
      this.playOrResume(msg);
      return;
    }

    if (msg.type === 'speech') {
      if (this.status !== 'responding' || !this.processingTimeout) return;
      if (this.latency) this.latency.speech = this.seconds(msg.timings?.['text_to_speech'] ?? 0) + ' s';
      this.playOrResume(msg);
      return;
    }

    if (msg.type === 'result') {
      this.turnCost = msg.cost_usd;
      this.preview = msg.transcription || this.preview;
      this.feedback = msg.saved_content ? `Zapisano: ${msg.saved_content}` : msg.response_text || '';
      this.speechText = msg.speech_text || '';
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
      if (msg.open_view) this.openView(msg.open_view, msg.view_filter, msg.view_date);
      if (msg.ui_action) this.applyVoiceAction(msg.ui_action);
      if (msg.open_view === 'notes' && msg.search_query != null) {
        this.notesListRef.searchAll(msg.search_query, msg.search_results);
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
    const text = this.speechText;
    this.speechText = '';
    if (!this.recorderRef.speak || (!msg.audio && !text)) return next();
    this.setStatus('responding');
    void this.audioPlayer.read(msg.audio, text).then(ok => {
      if (!ok) this.feedback += ' Nie udało się odtworzyć głosu. Sprawdź dźwięk przeglądarki.';
      this.setStatus('idle');
      next();
    });
  }

  private showRecorder(): void {
    cancelAnimationFrame(this.scrollFrame);
    this.scrollFrame = requestAnimationFrame(() => {
      this.recorderElement.nativeElement.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    });
  }

  private applyVoiceAction(action: string): void {
    const tabs = ['notes', 'calendar', 'costs', 'admin'] as const;
    switch (action) {
      case 'next_tab': case 'prev_tab': {
        const count = this.isAdmin() ? 4 : 3;
        const delta = action === 'next_tab' ? 1 : -1;
        this.openView(tabs[(this.activeTab + delta + count) % count]);
        break;
      }
      case 'calendar_notes': this.openView('calendar', 'note'); break;
      case 'refresh':
        if (this.activeTab === 3) {
          if (this.adminRef && !this.adminRef.editing && !this.adminRef.loading) this.adminRef.load();
        } else this.refreshViews([tabs[this.activeTab]]);
        this.openView(tabs[this.activeTab]);
        break;
      case 'clear': this.notesListRef.clearSearch(); this.openView('notes'); break;
      case 'clear_filters': this.openView(this.activeTab === 1 ? 'calendar' : 'notes', 'all'); break;
      case 'dark': case 'light':
        if (this.dark !== (action === 'dark')) this.toggleTheme();
        break;
      case 'speech_on': case 'speech_off':
        if (this.recorderRef.speak !== (action === 'speech_on')) this.recorderRef.toggleSpeech();
        break;
      case 'awake': case 'sleep':
        this.keepAwake = action === 'awake';
        void this.syncWake(true);
        break;
      case 'mic_off': this.voice.stopListening(); break;
      case 'pause_700': case 'pause_1200': case 'pause_2000': this.voice.setSilence(action.slice(6)); break;
    }
  }

  private openView(view: NonNullable<WsResult['open_view']>, filter?: WsResult['view_filter'], day?: string): void {
    const tabs = { notes: 0, calendar: 1, costs: 2, admin: 3 };
    if (view === 'admin' && !this.isAdmin()) {
      this.feedback = 'Panel jest dostępny tylko dla administratora.';
      return;
    }
    if (!(view in tabs)) return;
    if (view === 'calendar' && day !== undefined) this.calendarRef.selectDay(day);
    if (view === 'calendar' && (filter === 'event' || filter === 'note' || filter === 'task' || filter === 'all')) {
      this.calendarRef.setFilter(filter);
    } else if (view === 'notes' && filter && filter !== 'note') {
      this.notesListRef.clearSearch();
      this.notesListRef.selectCategory(filter === 'all' ? '' : filter);
    }
    this.activeTab = tabs[view];
    // Przewiń również wtedy, gdy żądana zakładka już była aktywna.
    cancelAnimationFrame(this.scrollFrame);
    this.scrollFrame = requestAnimationFrame(() => {
      const panel = this.viewPanel.nativeElement;
      panel.classList.add('voice-target');
      panel.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
  }

  noteDeleted(): void {
    this.notesListRef.clearSearch();
    this.refreshViews(['notes', 'calendar']);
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
    this.preview = this.feedback = this.speechText = '';
    this.latency = undefined;
    this.entries = [];
  }

  setStatus(s: AppStatus, msg = 'Przetwarzam...'): void {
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
