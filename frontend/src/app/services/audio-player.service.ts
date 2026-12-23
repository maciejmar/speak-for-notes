import { Injectable } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class AudioPlayerService {
  private currentAudio: HTMLAudioElement | null = null;
  private finishCurrent: (() => void) | null = null;

  /** Odtwórz MP3 (base64). Promise kończy się po odtworzeniu, błędzie lub stop(). */
  playBase64(base64Mp3: string): Promise<void> {
    this.stop();
    return new Promise<void>((resolve) => {
      const audio = new Audio(`data:audio/mpeg;base64,${base64Mp3}`);
      const done = () => {
        if (this.currentAudio === audio) {
          this.currentAudio = null;
          this.finishCurrent = null;
        }
        resolve();
      };
      this.currentAudio = audio;
      this.finishCurrent = done;
      audio.onended = done;
      audio.onerror = done;
      audio.play().catch((e) => {
        console.warn('Audio play blocked:', e);
        done();
      });
    });
  }

  stop(): void {
    const finish = this.finishCurrent;
    this.currentAudio?.pause();
    this.currentAudio = null;
    this.finishCurrent = null;
    finish?.();
  }
}
