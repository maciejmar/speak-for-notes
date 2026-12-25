import { Injectable, OnDestroy, inject } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { BehaviorSubject, Observable, Subject, firstValueFrom, takeUntil, timeout } from 'rxjs';
import { environment } from '../../environments/environment';
import { WsMessage, WsResult, WakeWordType } from '../models/notebook.models';

@Injectable({ providedIn: 'root' })
export class WebSocketService implements OnDestroy {
  private socket: WebSocket | null = null;
  private http = inject(HttpClient);
  private stopped = new Subject<void>();
  private continuation = '';
  private account = '';
  private generation = 0;
  usingHttp = false;
  private requestBinary = true;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  private connected$ = new BehaviorSubject<boolean>(false);
  private messages$ = new Subject<WsResult>();

  readonly isConnected$ = this.connected$.asObservable();
  readonly messages: Observable<WsResult> = this.messages$.asObservable();

  connect(account: string): void {
    this.account = account;
    if (this.socket?.readyState === WebSocket.OPEN || this.socket?.readyState === WebSocket.CONNECTING) return;

    const wsUrl = environment.wsUrl ||
      `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws`;
    let opened = false;
    try {
      this.socket = this.requestBinary ? new WebSocket(wsUrl, 'notebook.webm.v1') : new WebSocket(wsUrl);
    } catch {
      this.requestBinary = false;
      this.scheduleReconnect();
      return;
    }

    this.socket.onopen = event => {
      if (event.target !== this.socket) return;
      opened = true;
      this.connected$.next(true);
    };

    this.socket.onmessage = (event) => {
      if (event.target !== this.socket) return;
      try {
        const data: WsResult = JSON.parse(event.data);
        this.messages$.next(data);
      } catch {
        console.error('WS parse error');
      }
    };

    this.socket.onclose = (event) => {
      if (event.target !== this.socket) return;
      if (!opened) this.requestBinary = false;
      this.connected$.next(false);
      if (event.code === 4401) {
        window.location.reload();
        return;
      }
      this.scheduleReconnect();
    };

    this.socket.onerror = event => {
      if (event.target === this.socket) this.socket?.close();
    };
  }

  disconnect(): void {
    this.generation++;
    this.stopped.next();
    this.usingHttp = false;
    this.continuation = this.account = '';
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.connected$.next(false);
    this.socket?.close();
    this.socket = null;
  }

  private async deliver(message: WsMessage): Promise<void> {
    const continuation = message.wake_word === 'followup' ? this.continuation : '';
    this.continuation = '';
    // Choose the transport before sending. Never replay a possibly committed save.
    if (!continuation && this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(message));
      return;
    }
    const generation = this.generation;
    this.usingHttp = true;
    try {
      const reply = await firstValueFrom(this.http.post<WsResult & {continuation?: string}>('/api/voice', {
        ...message, split_audio: false, continuation, account: String(this.account),
      }).pipe(timeout(85000), takeUntil(this.stopped)));
      if (generation !== this.generation) return;
      this.continuation = reply.continuation || '';
      this.messages$.next(reply);
    } catch (error) {
      if (generation !== this.generation) return;
      const status = error instanceof HttpErrorResponse ? error.status : 0;
      const message = status === 409 ? 'Przerwano rozmowę. Powtórz całe polecenie.'
        : status === 413 ? 'Nagranie jest za duże. Nagraj krótsze.'
        : status === 403 ? 'Serwer odrzucił połączenie. Otwórz aplikację ponownie.'
        : 'Brak potwierdzenia z serwera. Przed powtórzeniem sprawdź listę notatek.';
      this.messages$.next({type: 'error', message});
    } finally {
      if (generation === this.generation) this.usingHttp = false;
    }
  }

  /** Krótkie polecenie rozpoznane już w przeglądarce – bez nagrania audio. */
  sendText(text: string, wakeWord: WakeWordType, speak: boolean): Promise<void> {
    return this.deliver({ type: 'text', speak, split_audio: true, wake_word: wakeWord, text });
  }

  sendAudio(audioBlob: Blob, wakeWord: WakeWordType, speak: boolean): Promise<void> {
    const generation = this.generation;
    if (!(wakeWord === 'followup' && this.continuation) && this.socket?.readyState === WebSocket.OPEN && this.socket.protocol === 'notebook.webm.v1') {
      this.continuation = '';
      const flags = {save: 0, respond: 2, followup: 4}[wakeWord] | Number(speak);
      this.socket.send(new Blob([new Uint8Array([flags]), audioBlob]));
      return Promise.resolve();
    }
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        if (generation !== this.generation) return resolve();
        const base64 = (reader.result as string).split(',')[1];
        resolve(this.deliver({ type: 'audio', speak, split_audio: true, wake_word: wakeWord, data: base64 }));
      };
      reader.onerror = reject;
      reader.readAsDataURL(audioBlob);
    });
  }

  resetConversation(): void {
    this.continuation = '';
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({type: 'reset'}));
  }

  private scheduleReconnect(): void {
    this.reconnectTimer = setTimeout(() => this.connect(this.account), 3000);
  }

  ngOnDestroy(): void {
    this.disconnect();
  }
}
