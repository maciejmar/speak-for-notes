import { Injectable } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class AudioPlayerService {
  private currentAudio: HTMLAudioElement | null = null;
  private finishCurrent: (() => void) | null = null;

  async read(mp3: string | null | undefined, text: string): Promise<boolean> {
    this.stop();
    if (mp3 && await this.playBase64(mp3)) return true;
    if (!text || !window.speechSynthesis) return false;
    return new Promise<boolean>(resolve => {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = 'pl-PL';
      const done = (ok: boolean) => {
        clearTimeout(timer);
        if (this.finishCurrent === cancel) this.finishCurrent = null;
        resolve(ok);
      };
      const cancel = () => { done(false); speechSynthesis.cancel(); };
      const timer = setTimeout(cancel, Math.max(15000, text.length * 180));
      this.finishCurrent = cancel;
      utterance.onend = () => done(true);
      utterance.onerror = () => done(false);
      speechSynthesis.speak(utterance);
    }).catch(() => false);
  }

  private playBase64(base64Mp3: string): Promise<boolean> {
    return new Promise<boolean>((resolve) => {
      const audio = new Audio(`data:audio/mpeg;base64,${base64Mp3}`);
      const timer = setTimeout(() => { audio.pause(); done(false); }, 10000);
      audio.onplaying = () => clearTimeout(timer);
      const done = (ok: boolean) => {
        clearTimeout(timer);
        if (this.currentAudio === audio) {
          this.currentAudio = null;
          this.finishCurrent = null;
        }
        resolve(ok);
      };
      this.currentAudio = audio;
      this.finishCurrent = () => done(true);
      audio.onended = () => done(true);
      audio.onerror = () => done(false);
      audio.play().catch(() => done(false));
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
