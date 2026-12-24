import { Injectable, NgZone, OnDestroy } from '@angular/core';
import { BehaviorSubject, Subject } from 'rxjs';
import { WakeWordType } from '../models/notebook.models';
import type {
  SpeechRecognition,
  SpeechRecognitionConstructor,
  SpeechRecognitionErrorEvent,
  SpeechRecognitionEvent,
} from './speech-recognition.types';

export type NavView = 'calendar' | 'notes' | 'costs';

export interface VoiceEvent {
  wakeWord: WakeWordType;
  audioBlob?: Blob; // nagranie (Whisper na serwerze)…
  text?: string;    // …albo polecenie rozpoznane już w przeglądarce
}

// Rozszerzenie Window o Web Speech API (prefixowane i standardowe)
interface SpeechWindow {
  SpeechRecognition?: SpeechRecognitionConstructor;
  webkitSpeechRecognition?: SpeechRecognitionConstructor;
}

// Parametry VAD (Voice Activity Detection)
const VAD_SILENCE_THRESHOLD = 0.01;   // próg głośności poniżej którego = cisza
const DEFAULT_SILENCE_MS = 2000;
const VAD_MAX_DURATION_MS = 30_000;   // max 30s nagrania
const FOLLOWUP_WAIT_MS = 8_000;       // czas na rozpoczęcie odpowiedzi na pytanie agenta

@Injectable({ providedIn: 'root' })
export class VoiceService implements OnDestroy {
  silenceMs = DEFAULT_SILENCE_MS;

  constructor(private zone: NgZone) {
    try {
      const stored = localStorage.getItem('notebook.silenceMs');
      if (stored === '700' || stored === '1200') this.silenceMs = Number(stored);
      else if (stored === null && localStorage.getItem('notebook.quickPause') === 'true') this.silenceMs = 1200;
    } catch { /* Pamięć przeglądarki może być wyłączona. */ }
  }

  setSilence(value: string): void {
    this.silenceMs = value === '700' || value === '1200' ? Number(value) : DEFAULT_SILENCE_MS;
    try { localStorage.setItem('notebook.silenceMs', String(this.silenceMs)); } catch { /* Tylko ta sesja. */ }
  }

  // Na telefonach kolejna sesja rozpoznawania może przerwać nagranie.
  readonly previewSupported = this.supported && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)
    && !(navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  previewEnabled = false; // Zgoda tylko do zamknięcia strony.
  previewText = '';
  private preview: SpeechRecognition | null = null;
  private previewTrack: MediaStreamTrack | null = null;
  private captureId = 0;
  private recognition: SpeechRecognition | null = null;
  private mediaRecorder: MediaRecorder | null = null;

  private activeWakeWord: WakeWordType | null = null;
  private restartTimer: ReturnType<typeof setTimeout> | null = null;
  private paused = false;            // przetwarzanie / odtwarzanie odpowiedzi
  private recordingPending = false;  // hasło wykryte, czekamy na mikrofon

  // VAD – detekcja ciszy przez Web Audio API
  private audioContext: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private vadTimer: ReturnType<typeof setTimeout> | null = null;
  private maxTimer: ReturnType<typeof setTimeout> | null = null;
  private vadInterval: ReturnType<typeof setInterval> | null = null;

  private isListening$ = new BehaviorSubject<boolean>(false);
  private isRecording$ = new BehaviorSubject<boolean>(false);
  private voiceEvent$ = new Subject<VoiceEvent>();
  private navigate$ = new Subject<NavView>();
  readonly noteSearch = new Subject<string>();
  private statusMsg$ = new BehaviorSubject<string>('Naciśnij mikrofon, aby aktywować');

  readonly isListening = this.isListening$.asObservable();
  readonly isRecording = this.isRecording$.asObservable();
  readonly voiceEvent = this.voiceEvent$.asObservable();
  /** Polecenie nawigacji („Notatnik, pokaż kalendarz”) – wykonywane bez serwera. */
  readonly navigate = this.navigate$.asObservable();
  readonly statusMessage = this.statusMsg$.asObservable();

  // Hasła aktywujące. Web Speech API nie zawsze wstawia przecinek i polskie znaki.
  private readonly WAKE_SAVE_RE = /notatniku?,?\s+zapisz/;
  // „powiedz” + polecenia zmian w notatkach – trafiają do agenta rozmowy
  private readonly WAKE_RESPOND_RE =
    /notatniku?,?\s+(powiedz|usu[ńn]|przenie[śs]|popraw|zmie[ńn]|przeczytaj|wpisz|dopisz)/;
  // Nawigacja wykonywana od razu w przeglądarce, bez serwera
  private readonly NAV_VERB_RE =
    /notatniku?,?\s+(poka[żz]|otw[óo]rz|przejd[źz]|prze[łl][ąa]cz|id[źz])/;
  private readonly NAV_TARGET_RE = /(kalendarz|notat|koszt)/;
  private readonly NAV_VIEWS: Record<string, NavView> = {
    kalendarz: 'calendar',
    notat: 'notes',
    koszt: 'costs',
  };
  // Wzorzec do wycinania hasła z transkrypcji Whisper
  private readonly STRIP_WAKE_REGEX =
    /^(notatniku?,\s*)?(zapisz|powiedz)[,:]?\s*/i;



  get supported(): boolean {
    return 'SpeechRecognition' in window || 'webkitSpeechRecognition' in window;
  }

  // ── Nasłuchiwanie na hasło ──────────────────────────────────────────────
  //
  // Zasady (Chrome pozwala na jedną aktywną sesję SpeechRecognition naraz):
  //  - w danej chwili istnieje co najwyżej jedna sesja (hasło albo podgląd),
  //  - zdarzenia starych sesji są ignorowane (porównanie rec === this.recognition),
  //  - restart sesji planuje wyłącznie _scheduleRestart() (jeden timer),
  //  - na czas przetwarzania i odtwarzania odpowiedzi nasłuchiwanie jest
  //    wstrzymane (pause/resume) – mikrofon nie słyszy wtedy syntezatora.

  startListening(): void {
    if (!this.supported) {
      this.statusMsg$.next('Przeglądarka nie obsługuje rozpoznawania mowy. Użyj Chrome.');
      return;
    }
    if (this.isListening$.value) return;

    this.isListening$.next(true);
    this.paused = false;
    this._setListeningStatus();
    this._startRecognition();
  }

  stopListening(): void {
    this.isListening$.next(false);
    this.paused = false;
    this._clearRestart();
    this._stopRecognition();
    this._stopRecording(false);
    this.statusMsg$.next('Naciśnij mikrofon, aby aktywować');
  }

  /** Wstrzymaj nasłuchiwanie (przetwarzanie notatki, odtwarzanie odpowiedzi). */
  pause(): void {
    this.paused = true;
    this._clearRestart();
    this._stopRecognition();
  }

  /** Wznów nasłuchiwanie – tylko jeśli użytkownik go nie wyłączył. */
  resume(): void {
    this.paused = false;
    if (!this.isListening$.value || this.isRecording$.value || this.recordingPending) return;
    this._setListeningStatus();
    this._scheduleRestart(300);
  }

  /**
   * Agent zadał pytanie – nagraj odpowiedź bez hasła aktywującego.
   * Jeśli użytkownik nic nie powie w ciągu FOLLOWUP_WAIT_MS, wracamy do
   * zwykłego nasłuchiwania na hasło.
   */
  listenForReply(): void {
    this.paused = false;
    if (!this.isListening$.value || this.isRecording$.value || this.recordingPending) {
      this.resume();
      return;
    }
    this.activeWakeWord = 'followup';
    this.recordingPending = true;
    this._clearRestart();
    this._stopRecognition();
    this.statusMsg$.next('Słucham odpowiedzi...');
    void this._startRecording();
  }

  private _setListeningStatus(): void {
    this.statusMsg$.next('Nasłuchuję... Powiedz „Notatnik, zapisz" lub „Notatnik, powiedz"');
  }

  private _canListen(): boolean {
    return (
      this.isListening$.value &&
      !this.paused &&
      !this.isRecording$.value &&
      !this.recordingPending
    );
  }

  private _clearRestart(): void {
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
  }

  private _scheduleRestart(delayMs: number): void {
    this._clearRestart();
    this.restartTimer = setTimeout(() => {
      this.restartTimer = null;
      this._startRecognition();
    }, delayMs);
  }

  private _stopRecognition(): void {
    const rec = this.recognition;
    this.recognition = null; // od teraz handlery tej sesji są ignorowane
    rec?.abort();
  }

  private _startRecognition(): void {
    if (this.recognition || !this._canListen()) return;

    const win = window as unknown as SpeechWindow;
    const SpeechRecognitionClass = win.SpeechRecognition ?? win.webkitSpeechRecognition;
    if (!SpeechRecognitionClass) return;

    const rec: SpeechRecognition = new SpeechRecognitionClass();
    rec.lang = 'pl-PL';
    rec.continuous = true;
    rec.interimResults = true;
    this.recognition = rec;

    rec.onresult = (event: SpeechRecognitionEvent) => {
      if (rec !== this.recognition) return;
      this.zone.run(() => {
        const results = Array.from({ length: event.results.length }, (_, i) => event.results[i]);
        const transcript = results
          .map((r) => r[0].transcript)
          .join(' ')
          .toLowerCase()
          .trim();
        const isFinal = results.length > 0 && results[results.length - 1].isFinal;
        this._checkForWakeWord(transcript, isFinal);
      });
    };

    rec.onerror = (e: SpeechRecognitionErrorEvent) => {
      if (rec !== this.recognition) return;
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        this.zone.run(() => {
          this.stopListening();
          this.statusMsg$.next('Brak dostępu do mikrofonu – zezwól w ustawieniach przeglądarki.');
        });
      }
      // Pozostałe błędy (np. 'no-speech', 'network') – sesja i tak się kończy,
      // restart zaplanuje onend.
    };

    rec.onend = () => {
      if (rec !== this.recognition) return;
      this.recognition = null;
      this.zone.run(() => this._scheduleRestart(300));
    };

    try {
      rec.start();
    } catch {
      this.recognition = null;
      this._scheduleRestart(1000);
    }
  }

  // ── Detekcja hasła ──────────────────────────────────────────────────────

  private _checkForWakeWord(transcript: string, isFinal = false): void {
    if (this.isRecording$.value || this.recordingPending) return;

    // Nie przełączaj na MediaRecorder w połowie zdania „Notatnik, powiedz, pokaż…”.
    // Samo zakończone „powiedz” nadal rozpoczyna nagrywanie po pauzie.
    const prefix = /notatniku?[,.:]?\s+powiedz\b[\s,.:?!-]*/.exec(transcript);
    if (prefix) {
      if (!isFinal) return;
      const command = transcript.slice(prefix.index + prefix[0].length).trim();
      if (!command) {
        this._beginCapture('respond');
        return;
      }
      if (!/^(?:znajd[źz]|wyszukaj|szukaj|poka[żz]|otw[óo]rz|przejd[źz]|prze[łl][ąa]cz|id[źz])(?:\s|$)/.test(command)) {
        this.sendRecognizedCommand(command);
        return;
      }
      transcript = `notatnik ${command}`;
    }

    // 1. Nawigacja: „Notatnik, pokaż kalendarz”, „Notatnik, przejdź do kosztów”
    // Nie ucinaj dopowiedzenia „o …” po częściowym wyniku „pokaż notatki”.
    const search = /notatniku?,?\s+(?:znajd[źz]|wyszukaj|szukaj)(?:\s+(.*))?$/.exec(transcript);
    const nav = this.NAV_VERB_RE.exec(transcript);
    if (search || (nav && nav[1].startsWith('poka') && /notatk/.test(transcript.slice(nav.index + nav[0].length)))) {
      if (!isFinal) return;
      const rest = search ? (search[1] ?? '') : transcript.slice(nav!.index + nav![0].length);
      const query = rest.trim().replace(/^(?:mi\s+)?(?:moje\s+)?(?:w\s+)?notatk\S*\s*/i, '')
        .replace(/^(?:o|na temat|dotycz[ąa]ce)\s+/i, '').replace(/[.?!]+$/, '').trim();
      this._stopRecognition();
      this.navigate$.next('notes');
      this.noteSearch.next(query);
      this._scheduleRestart(300);
      return;
    }
    if (nav) {
      const rest = transcript.slice(nav.index + nav[0].length);
      const target = this.NAV_TARGET_RE.exec(rest);
      if (target) {
        this.navigate$.next(this.NAV_VIEWS[target[1]]);
        // Nowa sesja rozpoznawania – inaczej to samo polecenie wykryłoby się ponownie
        this._stopRecognition();
        this._scheduleRestart(300);
        return;
      }
      // Cel jeszcze nie padł – czekamy na koniec zdania. Jeśli to nie nawigacja
      // („pokaż mi zadania na jutro”), wysyłamy rozpoznany tekst do agenta –
      // nagranie zaczęłoby się dopiero po tym, jak użytkownik już to powiedział.
      if (isFinal) {
        const command = transcript.slice(nav.index).trim();
        this.sendRecognizedCommand(command);
      }
      return;
    }

    // 2. Hasła z nagraniem polecenia
    const type: WakeWordType | null = this.WAKE_SAVE_RE.test(transcript)
      ? 'save'
      : this.WAKE_RESPOND_RE.test(transcript)
        ? 'respond'
        : null;
    if (type) this._beginCapture(type);
  }

  private sendRecognizedCommand(text: string): void {
    this._stopRecognition();
    this.paused = true;
    this.statusMsg$.next('Przetwarzam...');
    this.voiceEvent$.next({ wakeWord: 'respond', text });
  }

  private _beginCapture(type: WakeWordType): void {
    this.activeWakeWord = type;
    // Od tej chwili blokujemy restart rozpoznawania (getUserMedia jest asynchroniczne)
    this.recordingPending = true;
    this._clearRestart();
    this._stopRecognition();

    this.statusMsg$.next(type === 'save' ? 'Słucham... Powiedz notatkę' : 'Słucham... Powiedz, o co chodzi');
    void this._startRecording();
  }

  setPreview(enabled: boolean): void {
    this.previewEnabled = enabled && this.previewSupported;
    if (!this.previewEnabled) this._stopPreview();
  }

  // Wyłącznie podgląd: nawet isFinal nie trafia do komend ani do voiceEvent.
  private _startPreview(stream: MediaStream): void {
    if (!this.previewEnabled) return;
    try {
      const win = window as unknown as SpeechWindow;
      const Recognition = win.SpeechRecognition ?? win.webkitSpeechRecognition;
      if (!Recognition) return;
      const rec = new Recognition();
      this.preview = rec;
      rec.lang = 'pl-PL';
      rec.continuous = true;
      rec.interimResults = true;
      rec.onresult = event => {
        if (rec !== this.preview) return;
        this.zone.run(() => {
          this.previewText = Array.from(event.results, r => r[0].transcript.trim()).join(' ').trim();
        });
      };
      rec.onerror = rec.onend = () => {
        if (rec === this.preview) this.zone.run(() => this._stopPreview());
      };
      // Nowe przeglądarki przyjmują ścieżkę audio, starsze ignorują argument.
      this.previewTrack = stream.getAudioTracks()[0].clone();
      (rec as SpeechRecognition & { start(track: MediaStreamTrack): void }).start(this.previewTrack);
    } catch {
      this._stopPreview();
    }
  }

  private _stopPreview(): void {
    const rec = this.preview;
    this.preview = null;
    this.previewText = '';
    this.previewTrack?.stop();
    this.previewTrack = null;
    try { rec?.abort(); } catch { /* Sesja już się zakończyła. */ }
  }

  // ── Nagrywanie z VAD ────────────────────────────────────────────────────

  private async _startRecording(): Promise<void> {
    const id = ++this.captureId;
    let input: MediaStream | undefined;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      input = stream;

      // Użytkownik wyłączył nasłuchiwanie w trakcie uzyskiwania mikrofonu
      if (id !== this.captureId || !this.isListening$.value || !this.activeWakeWord) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }

      const audioChunks: Blob[] = [];

      // Web Audio API do detekcji ciszy (VAD)
      this.audioContext = new AudioContext();
      const source = this.audioContext.createMediaStreamSource(stream);
      this.analyser = this.audioContext.createAnalyser();
      this.analyser.fftSize = 512;
      source.connect(this.analyser);

      this.mediaRecorder = new MediaRecorder(stream, {
        mimeType: MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
          ? 'audio/webm;codecs=opus'
          : 'audio/webm',
      });

      this.mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunks.push(e.data);
      };

      this.mediaRecorder.onerror = () => {
        if (id === this.captureId) this._stopRecording(false);
      };
      this.mediaRecorder.onstop = () => {
        // Zwolnij mikrofon (gaśnie wskaźnik nagrywania w przeglądarce/systemie)
        stream.getTracks().forEach((t) => t.stop());
        if (id !== this.captureId) return;
        this.mediaRecorder = null;
        this._stopPreview();
        this._cleanupVad();

        const blob = new Blob(audioChunks, { type: 'audio/webm' });
        const wakeWord = this.activeWakeWord;
        this.activeWakeWord = null;

        this.zone.run(() => {
          this.isRecording$.next(false);
          if (wakeWord && blob.size > 1000) {
            // Czekamy na odpowiedź serwera – AppComponent wywoła resume()
            this.paused = true;
            this.statusMsg$.next('Przetwarzam...');
            this.voiceEvent$.next({ wakeWord, audioBlob: blob });
          } else {
            this.resume();
          }
        });
      };

      this.mediaRecorder.start(100);
      this.recordingPending = false;
      this.isRecording$.next(true);
      this._startVad();
      this._startPreview(stream);
    } catch {
      input?.getTracks().forEach(t => t.stop());
      if (id !== this.captureId) return;
      this._cleanupVad();
      this.mediaRecorder = null;
      this.isRecording$.next(false);
      this.recordingPending = false;
      this.activeWakeWord = null;
      this.statusMsg$.next('Brak dostępu do mikrofonu.');
      this._scheduleRestart(1000);
    }
  }

  stopRecording(): void {
    this._stopRecording(true);
  }

  private _stopRecording(emitEvent: boolean): void {
    this._stopPreview();
    if (!emitEvent) {
      this.activeWakeWord = null;
      if (this.recordingPending) {
        this.captureId++;
        this.recordingPending = false;
      }
    }
    this._cleanupVad();
    if (this.mediaRecorder?.state === 'recording') {
      this.mediaRecorder.stop();
    }
  }

  // ── VAD – detekcja ciszy przez AudioContext ─────────────────────────────

  private _startVad(): void {
    const dataArray = new Float32Array(this.analyser!.fftSize);
    let silenceStart: number | null = null;
    let heardSpeech = false;
    const isFollowup = this.activeWakeWord === 'followup';

    // Odpowiedź na pytanie: bez mowy przez kilka sekund → rezygnujemy (bez wysyłania)
    if (isFollowup) {
      this.vadTimer = setTimeout(() => {
        if (!heardSpeech) this._stopRecording(false);
      }, FOLLOWUP_WAIT_MS);
    }

    this.vadInterval = setInterval(() => {
      this.analyser!.getFloatTimeDomainData(dataArray);
      const rms = Math.sqrt(dataArray.reduce((s, v) => s + v * v, 0) / dataArray.length);

      if (rms < VAD_SILENCE_THRESHOLD) {
        // Przy odpowiedzi na pytanie cisza liczy się dopiero, gdy użytkownik zaczął mówić
        if (isFollowup && !heardSpeech) return;
        if (silenceStart === null) silenceStart = Date.now();
        else if (Date.now() - silenceStart >= (heardSpeech ? this.silenceMs : DEFAULT_SILENCE_MS)) {
          this._stopRecording(true);
        }
      } else {
        silenceStart = null; // mowa wykryta → resetuj licznik ciszy
        heardSpeech = true;
      }
    }, 100);

    // Bezpieczny limit maksymalny
    this.maxTimer = setTimeout(() => this._stopRecording(true), VAD_MAX_DURATION_MS);
  }

  private _cleanupVad(): void {
    if (this.vadInterval) { clearInterval(this.vadInterval); this.vadInterval = null; }
    if (this.vadTimer) { clearTimeout(this.vadTimer); this.vadTimer = null; }
    if (this.maxTimer) { clearTimeout(this.maxTimer); this.maxTimer = null; }
    this.audioContext?.close();
    this.audioContext = null;
    this.analyser = null;
  }

  // Getter używany przez AppComponent do sprawdzenia stanu
  get isCurrentlyListening(): boolean {
    return this.isListening$.value;
  }

  // Wzorzec do wycinania hasła – eksportowany dla backendu (info dla serwera)
  get stripWakeRegex(): RegExp {
    return this.STRIP_WAKE_REGEX;
  }

  ngOnDestroy(): void {
    this.stopListening();
    this._clearRestart();
  }
}
