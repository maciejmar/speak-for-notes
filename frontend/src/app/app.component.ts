import {
  Component,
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
import { PwaBannerComponent } from './components/pwa-banner/pwa-banner.component';
import { AudioPlayerService } from './services/audio-player.service';
import { NavView, VoiceService } from './services/voice.service';
import { WebSocketService } from './services/websocket.service';
import { AppStatus, WsResult } from './models/notebook.models';

@Component({
  selector: 'app-root',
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
    PwaBannerComponent,
  ],
  template: `
    <!-- PWA: baner instalacji i aktualizacji -->
    <app-pwa-banner></app-pwa-banner>

    <div class="app-shell">
      <header class="masthead">
        <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
          <path d="M3 16v5m6-11v16m6-22v28m6-20v12m6-16v19m6-12v6" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round"/>
        </svg>
        <h1>Notatnik <span>głosowy</span></h1>
        <span class="connection" [class.online]="connected">{{ connected ? 'Połączono' : 'Łączenie…' }}</span>
      </header>
      <!-- Lewa kolumna: mikrofon + rozmowa -->
      <div class="main-panel">
        <app-voice-recorder #recorder></app-voice-recorder>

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
          <app-conversation [entries]="entries"></app-conversation>
        </div>
      </div>

      <!-- Prawa kolumna: notatki + kalendarz -->
      <div class="side-panel">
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
        </mat-tab-group>
      </div>
    </div>

    <!-- Status overlay (przetwarzanie) -->
    <div class="processing-overlay" role="status" *ngIf="status === 'processing'">
      <div class="processing-inner">
        <p *ngIf="preview">{{ preview }}</p>
        <div class="spinner-ring"></div>
        <span>{{ processingMsg }}</span>
      </div>
    </div>
  `,
  styleUrls: ['./app.component.scss'],
})
export class AppComponent implements OnInit, OnDestroy {
  @ViewChild('recorder') recorderRef!: VoiceRecorderComponent;
  @ViewChild('notesList') notesListRef!: NotesListComponent;
  @ViewChild('calendarView') calendarRef!: CalendarViewComponent;
  @ViewChild('costView') costRef!: CostViewComponent;

  entries: ConversationEntry[] = [];
  connected = false;
  preview = '';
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

  ngOnInit(): void {
    this.ws.connect();

    // Aktualizuj status połączenia w komponencie rekordera
    this.subs.add(
      this.ws.isConnected$.subscribe((c) => {
        this.connected = c;
        if (!c) {
          // Odpowiedź na wysłane nagranie już nie przyjdzie – nie blokuj nasłuchiwania
          if (this.status === 'processing') this.finishProcessing();
        }
      })
    );

    // Obsługuj wiadomości z WebSocket
    this.subs.add(
      this.ws.messages.subscribe((msg) => this.handleWsMessage(msg))
    );

    // Nawigacja głosowa wykonywana od razu („Notatnik, pokaż kalendarz”)
    this.subs.add(this.voice.navigate.subscribe((view) => this.openView(view)));

    // Obsługuj zdarzenia głosowe
    this.subs.add(
      this.voice.voiceEvent.subscribe(async ({ wakeWord, audioBlob, text }) => {
        this.setStatus('processing', text ? 'Przetwarzam polecenie...' : 'Transkrybuję nagranie...');
        // Zabezpieczenie: backend ma limit 60 s – po 90 s bez odpowiedzi odblokuj UI
        this.clearProcessingTimeout();
        this.processingTimeout = setTimeout(() => {
          this.snack.open('Brak odpowiedzi serwera.', 'OK', { duration: 4000 });
          this.finishProcessing();
        }, 90_000);
        try {
          if (text) this.ws.sendText(text, wakeWord);
          else if (audioBlob) await this.ws.sendAudio(audioBlob, wakeWord);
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

    if (msg.type === 'result') {
      this.entries = [
        ...this.entries,
        { timestamp: new Date(), result: msg },
      ];

      // Odśwież tylko te widoki, w których zmieniły się dane (bez przeładowania strony)
      this.refreshViews(msg.changed ?? []);

      // Agent może przełączyć zakładkę („pokaż mi kalendarz”)
      if (msg.open_view) this.openView(msg.open_view);

      this.clearProcessingTimeout();
      this.setStatus('idle');

      // Wróć do nasłuchiwania dopiero po odczytaniu odpowiedzi – inaczej
      // mikrofon słyszałby syntezator mowy.
      // Gdy agent zadał pytanie – od razu nasłuchuj odpowiedzi (bez hasła).
      const next = () =>
        msg.awaiting_reply ? this.voice.listenForReply() : this.voice.resume();
      if (msg.audio) {
        this.audioPlayer.playBase64(msg.audio).then(next);
      } else {
        next();
      }
    }
  }

  private openView(view: NavView): void {
    const tabs: Record<NavView, number> = { notes: 0, calendar: 1, costs: 2 };
    if (view in tabs) this.activeTab = tabs[view];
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
    this.entries = [];
  }

  setStatus(s: AppStatus, msg = 'Przetwarzam...'): void {
    this.preview = '';
    this.status = s;
    this.processingMsg = msg;
    this.recorderRef?.setStatus(s);
  }

  ngOnDestroy(): void {
    this.clearProcessingTimeout();
    this.audioPlayer.stop();
    this.subs.unsubscribe();
    this.ws.disconnect();
  }
}
