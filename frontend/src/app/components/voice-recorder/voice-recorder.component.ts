import {
  Component,
  EventEmitter,
  Input,
  OnDestroy,
  OnInit,
  Output,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { Subscription } from 'rxjs';
import { DotWaveDirective, WaveStyle } from './dot-wave.directive';
import { AppStatus } from '../../models/notebook.models';
import { VoiceService } from '../../services/voice.service';

@Component({
  selector: 'app-voice-recorder',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, DotWaveDirective],
  template: `
    <div class="recorder-wrap" [class.live]="isListening || isRecording" [class.recording]="isRecording" [class.mesh]="background === 'mesh'" [class.cube]="background === 'cube'">
      <canvas [dotWave]="isListening || isRecording" [waveStyle]="background" aria-hidden="true"></canvas>
      <div class="art" aria-hidden="true">
        <svg viewBox="0 0 420 268" fill="none">
          <defs>
            <linearGradient id="halo" x2="80%" y2="100%">
              <stop stop-color="#ffdeab"/><stop offset=".41" stop-color="#fa7923"/>
              <stop offset=".76" stop-color="#f39d9f"/><stop offset="1" stop-color="#8672ff"/>
            </linearGradient>
            <radialGradient id="well" cx="45%" cy="30%" r="72%">
              <stop stop-color="#303680"/><stop offset="1" stop-color="#0c0c2b"/>
            </radialGradient>
          </defs>
          <circle cx="221" cy="134" r="122" [attr.fill]="isRecording ? '#ff304d' : 'url(#halo)'"/>
          <circle cx="221" cy="134" r="111" fill="url(#well)"/>
        </svg>
        <div class="studio" *ngIf="isListening || isRecording">
          <div class="portrait" [class.paused]="status === 'processing'"></div>
        </div>
        <svg *ngIf="!isListening && !isRecording" class="idle" viewBox="0 0 420 268" stroke="url(#capsule)" stroke-width="8" fill="none" stroke-linecap="round">
          <defs>
            <linearGradient id="capsule" gradientUnits="userSpaceOnUse" x1="189" y1="74" x2="241" y2="195">
              <stop stop-color="white"/><stop offset=".35" stop-color="#ffe0ac"/>
              <stop offset=".68" stop-color="#f39d9f"/><stop offset="1" stop-color="#b5baff"/>
            </linearGradient>
          </defs>
          <rect x="196" y="72" width="50" height="88" rx="25"/>
          <path d="M177 134a44 44 0 0 0 88 0m-44 44v20m-24 0h48m-49-91h14m-14 17h14"/>
        </svg>
      </div>
      <div class="controls">
        <h2 *ngIf="!isRecording">{{ status === 'processing' ? (stage || 'Przetwarzam…') : status === 'responding' ? 'Lektor…' : isListening ? 'Czuwam' : 'Co zapisać?' }}</h2>
        <div *ngIf="isRecording" class="record-wave" role="status">
          <strong>● Nagrywam</strong>
          <svg viewBox="0 0 202 54" aria-hidden="true" stroke="currentColor" stroke-width="5" stroke-linecap="round">
            <line *ngFor="let h of peaks; index as i" [attr.x1]="5+i*8" [attr.x2]="5+i*8"
              [attr.y1]="25-h*voice.level" [attr.y2]="29+h*voice.level" />
          </svg>
        </div>
        <p *ngIf="!busy && (isListening || statusMessage !== 'Naciśnij mikrofon, aby aktywować')">{{ statusMessage }}</p>
        <div class="actions">
          <button type="button" class="mic-btn" [disabled]="busy" (click)="toggleListening()">
            <mat-icon>{{ isListening ? 'mic_off' : 'mic' }}</mat-icon>{{ isListening ? 'Wyłącz mikrofon' : 'Włącz mikrofon' }}
          </button>
          <button type="button" *ngIf="isRecording" (click)="stopRecording()"><mat-icon>stop</mat-icon>Wyślij</button>
          <ng-container *ngIf="!isRecording && serverAudio">
            <button type="button" class="direct" [disabled]="busy" (click)="voice.dictate('save')">Dyktuj notatkę</button>
            <button type="button" class="direct" [disabled]="busy" (click)="voice.dictate('respond')">Zadaj pytanie</button>
          </ng-container>
        </div>
        <div class="options" *ngIf="!isRecording">
          <label class="pause-choice">Cisza
            <select [value]="voice.silenceMs" (change)="voice.setSilence(pause.value)" #pause>
              <option value="700">0,7 s</option>
              <option value="1200">1,2 s</option>
              <option value="2000">2 s</option>
            </select>
          </label>
          <label><input type="checkbox" [checked]="speak" (change)="toggleSpeech()">Lektor</label>
          <label class="pause-choice">Tło
            <select [value]="background" (change)="setBackground(bg.value)" #bg>
              <option value="dots">Kropki</option>
              <option value="mesh">Sieć 3D</option>
              <option value="cube">Kostka 3D</option>
            </select>
          </label>
        </div>
        <div class="preview-choice" *ngIf="voice.previewSupported && (!isRecording || voice.previewEnabled)">
          <label><input #preview type="checkbox" [checked]="voice.previewEnabled"
            (change)="voice.setPreview(preview.checked)" aria-describedby="preview-info">Podgląd na żywo</label>
          <small id="preview-info">Przeglądarka może wysłać nagranie do dostawcy rozpoznawania mowy. Podgląd nie zastępuje transkrypcji na serwerze.</small>
        </div>
        <details class="vocabulary" *ngIf="voice.lastRecordingUrl && !isRecording">
          <summary>Odsłuchaj ostatnie nagranie</summary>
          <small>Tak brzmi dźwięk wysłany do rozpoznawania mowy. Jeśli jest cichy, ucięty lub zniekształcony, błędy biorą się z nagrania.</small>
          <audio controls preload="none" [src]="voice.lastRecordingUrl"></audio>
        </details>
        <p class="live-preview" *ngIf="isRecording && voice.previewText"><strong>Wstępnie:</strong> {{ voice.previewText }}</p>
        <details class="vocabulary" [hidden]="isRecording" (toggle)="loadTerms(dictionary.open)" #dictionary>
          <summary>Mój słownik</summary>
          <small>Jedna fraza w wierszu, do 50 fraz i 800 znaków. Wskazówki mogą trafić z nagraniem do dostawcy transkrypcji. Nie podawaj haseł ani danych poufnych.</small>
          <textarea aria-label="Słownictwo do dyktowania" placeholder="Planimetria&#10;Trygonometria" rows="3" maxlength="850" [disabled]="!loaded || saving" [value]="terms" #words></textarea>
          <button type="button" class="direct" [disabled]="!loaded || saving" (click)="saveTerms(words.value)">Zapisz słownik</button>
          <span role="status">{{ termStatus }}</span>
        </details>
      </div>
    </div>
  `,
  styleUrls: ['./voice-recorder.component.scss'],
})
export class VoiceRecorderComponent implements OnInit, OnDestroy {
  @Input() stage = '';
  @Output() connected = new EventEmitter<boolean>();

  isListening = false;
  readonly peaks = [2,6,9,4,10,16,8,6,13,20,11,16,22,17,9,5,11,16,8,14,9,4,8,5,2];
  isRecording = false;
  statusMessage = 'Naciśnij mikrofon, aby aktywować';

  status: AppStatus = 'idle';
  get busy(): boolean { return this.status === 'processing' || this.status === 'responding'; }

  private subs = new Subscription();

  speak = true;
  background: WaveStyle = 'dots';

  serverAudio = true;
  terms = '';
  loaded = false;
  saving = false;
  termStatus = '';

  loadTerms(open: boolean): void {
    if (!open || this.loaded) return;
    this.subs.add(this.http.get<{terms: string[]}>('/api/vocabulary').subscribe({
      next: result => { this.terms = result.terms.join('\n'); this.loaded = true; this.termStatus = ''; },
      error: () => this.termStatus = 'Nie udało się pobrać słownika.',
    }));
  }

  saveTerms(value: string): void {
    const terms = value.split('\n').map(s => s.trim()).filter(Boolean);
    this.saving = true;
    this.subs.add(this.http.put<{terms: string[]}>('/api/vocabulary', {terms}).subscribe({
      next: result => { this.terms = result.terms.join('\n'); this.termStatus = 'Zapisano.'; this.saving = false; },
      error: () => { this.termStatus = 'Nie zapisano. Sprawdź limit: 50 fraz, do 60 znaków każda, 800 łącznie.'; this.saving = false; },
    }));
  }

  constructor(public voice: VoiceService, private http: HttpClient) {
    try {
      this.speak = localStorage.getItem('notebook.speak') !== 'false';
      this.background = this.toStyle(localStorage.getItem('notebook.background'));
    } catch { /* Tryb prywatny */ }
  }

  private toStyle(value: string | null): WaveStyle {
    return value === 'mesh' || value === 'cube' ? value : 'dots';
  }

  setBackground(value: string): void {
    this.background = this.toStyle(value);
    try { localStorage.setItem('notebook.background', this.background); } catch { /* Tylko ta sesja */ }
  }

  toggleSpeech(): void {
    this.speak = !this.speak;
    try { localStorage.setItem('notebook.speak', String(this.speak)); } catch { /* Tylko ta sesja */ }
  }

  ngOnInit(): void {
    this.subs.add(this.http.get<{server_audio: boolean}>('/api/voice-settings').subscribe({
      next: options => this.serverAudio = options.server_audio !== false,
      error: () => this.serverAudio = true,
    }));

    this.subs.add(
      this.voice.isListening.subscribe((v) => (this.isListening = v))
    );
    this.subs.add(
      this.voice.isRecording.subscribe((v) => (this.isRecording = v))
    );
    this.subs.add(
      this.voice.statusMessage.subscribe((v) => (this.statusMessage = v))
    );
  }


  toggleListening(): void {
    if (this.isListening) {
      this.voice.stopListening();
    } else {
      this.voice.startListening();
    }
  }

  stopRecording(): void {
    this.voice.stopRecording();
  }


  setStatus(status: AppStatus): void {
    this.status = status;
  }

  ngOnDestroy(): void {
    this.subs.unsubscribe();
  }
}
