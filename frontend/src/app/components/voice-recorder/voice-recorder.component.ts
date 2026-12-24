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
import { MatTooltipModule } from '@angular/material/tooltip';
import { Subscription } from 'rxjs';
import { AppStatus } from '../../models/notebook.models';
import { VoiceService } from '../../services/voice.service';

@Component({
  selector: 'app-voice-recorder',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatTooltipModule],
  template: `
    <div class="recorder-wrap" [class.live]="isListening || isRecording">
      <div class="app-title">{{ isRecording ? 'Nagrywanie' : isListening ? 'Mikrofon aktywny' : 'Dyktafon' }}</div>

      <!-- Centralny przycisk mikrofonu -->
      <div class="mic-container" [class.active]="isListening" [class.recording]="isRecording">
        <div *ngIf="isListening || isRecording" class="studio" aria-hidden="true">
          <div class="portrait" [class.paused]="status === 'processing'"></div>
        </div>

        <button
          mat-fab
          class="mic-btn"
          [class.listening]="isListening && !isRecording"
          [class.recording]="isRecording"
          [class.processing]="status === 'processing'"
          (click)="toggleListening()"
          [attr.aria-label]="isListening ? 'Wyłącz mikrofon' : 'Włącz mikrofon'"
          [matTooltip]="isListening ? 'Zatrzymaj nasłuchiwanie' : 'Aktywuj nasłuchiwanie'"
        >
          <svg *ngIf="!isListening && !isRecording" width="36" height="36" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">
            <rect x="11" y="3" width="10" height="17" rx="5"/><path d="M7 14a9 9 0 0 0 18 0M16 23v6m-5 0h10"/>
          </svg>
          <span *ngIf="isListening || isRecording" class="power" aria-hidden="true"></span>
        </button>
      </div>

      <!-- Fale audio (widoczne podczas nagrywania) -->
      <div class="audio-waves" *ngIf="isRecording">
        <div class="wave" *ngFor="let i of [1,2,3,4,5,6,7]" [style.animation-delay]="(i * 0.1) + 's'"></div>
      </div>

      <!-- Komunikat statusu -->
      <p class="status-text" [class.recording-text]="isRecording">{{ statusMessage }}</p>

      <!-- Hasła aktywujące -->
      <div class="wake-words" *ngIf="!isListening">
        <div class="wake-word-chip">
          <mat-icon>save</mat-icon>
          <span>„Notatnik, zapisz"</span>
        </div>
        <div class="wake-word-chip">
          <mat-icon>chat</mat-icon>
          <span>„Notatnik, powiedz"</span>
        </div>
      </div>

      <!-- Przycisk zatrzymania nagrywania -->
      <button
        *ngIf="isRecording"
        mat-stroked-button
        class="stop-btn"
        (click)="stopRecording()"
      >
        <mat-icon>stop</mat-icon> Zatrzymaj nagrywanie
      </button>

      <label class="pause-choice" *ngIf="!isRecording">Koniec nagrania po ciszy
        <select [value]="voice.silenceMs" (change)="voice.setQuickPause(pause.value === '1200')" #pause>
          <option value="1200">1,2 s</option>
          <option value="2000">2 s</option>
        </select>
      </label>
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

  constructor(readonly voice: VoiceService) {}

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
