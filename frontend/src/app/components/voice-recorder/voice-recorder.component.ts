import {
  Component,
  EventEmitter,
  OnDestroy,
  OnInit,
  Output,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { Subscription } from 'rxjs';
import { AppStatus } from '../../models/notebook.models';
import { VoiceService } from '../../services/voice.service';

@Component({
  selector: 'app-voice-recorder',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule],
  template: `
    <div class="recorder-wrap" [class.live]="isListening || isRecording">
      <div class="art" aria-hidden="true">
        <svg viewBox="0 0 420 268" fill="none">
          <g stroke="var(--rose)">
            <path *ngFor="let n of lines" [attr.transform]="'translate(0 '+n*6+')'"
              d="M-10 105C120 -101 120 230 257 75S424 66 460 87" />
          </g>
          <circle cx="221" cy="134" r="111" fill="var(--citrus)"/>
          <circle cx="221" cy="134" r="95" fill="var(--ink)"/>
          <path d="M87 31v32M71 47h32m250 130v52m-26-26h52" stroke="var(--rose)" stroke-width="4"/>
        </svg>
        <div class="studio" *ngIf="isListening || isRecording">
          <div class="portrait" [class.paused]="status === 'processing'"></div>
        </div>
        <svg *ngIf="!isListening && !isRecording" class="idle" viewBox="0 0 420 268" stroke="white" stroke-width="8" fill="none" stroke-linecap="round">
          <rect x="196" y="72" width="50" height="88" rx="25"/>
          <path d="M177 134a44 44 0 0 0 88 0m-44 44v20m-24 0h48m-49-91h14m-14 17h14"/>
        </svg>
      </div>
      <div class="controls">
        <h2>{{ status === 'processing' ? 'Przetwarzam…' : isRecording ? 'Nagrywam…' : isListening ? 'Słucham…' : 'Co zapisać?' }}</h2>
        <p *ngIf="isListening || statusMessage !== 'Naciśnij mikrofon, aby aktywować'">{{ statusMessage }}</p>
        <div class="actions">
          <button type="button" class="mic-btn" [disabled]="status === 'processing'" (click)="toggleListening()">
            <mat-icon>{{ isListening ? 'mic_off' : 'mic' }}</mat-icon>{{ isListening ? 'Wyłącz mikrofon' : 'Włącz mikrofon' }}
          </button>
          <button type="button" *ngIf="isRecording" (click)="stopRecording()"><mat-icon>stop</mat-icon>Wyślij</button>
        </div>
        <div class="options" *ngIf="!isRecording">
          <label class="pause-choice">Cisza
            <select [value]="voice.silenceMs" (change)="voice.setQuickPause(pause.value === '1200')" #pause>
              <option value="1200">1,2 s</option>
              <option value="2000">2 s</option>
            </select>
          </label>
          <label><input type="checkbox" [checked]="speak" (change)="toggleSpeech()">Lektor</label>
        </div>
      </div>
    </div>
  `,
  styleUrls: ['./voice-recorder.component.scss'],
})
export class VoiceRecorderComponent implements OnInit, OnDestroy {
  @Output() connected = new EventEmitter<boolean>();

  isListening = false;
  isRecording = false;
  statusMessage = 'Naciśnij mikrofon, aby aktywować';

  status: AppStatus = 'idle';

  private subs = new Subscription();

  readonly lines = Array.from({ length: 28 }, (_, i) => i);
  speak = true;

  constructor(readonly voice: VoiceService) {
    try { this.speak = localStorage.getItem('notebook.speak') !== 'false'; } catch { /* Tryb prywatny */ }
  }

  toggleSpeech(): void {
    this.speak = !this.speak;
    try { localStorage.setItem('notebook.speak', String(this.speak)); } catch { /* Tylko ta sesja */ }
  }

  ngOnInit(): void {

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
