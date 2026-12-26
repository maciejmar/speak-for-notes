// 'followup' – odpowiedź na pytanie agenta, nagrana bez hasła
export type WakeWordType = 'save' | 'respond' | 'followup';
export type Intent = 'save_note' | 'add_calendar' | 'respond' | 'unknown' | 'cancelled';
export type NoteCategory = 'address' | 'thought' | 'task' | 'event' | 'general';
export type AppStatus =
  | 'idle'
  | 'listening'
  | 'recording'
  | 'processing'
  | 'responding';

export interface WsMessage {
  type: 'audio' | 'text' | 'reset';
  speak?: boolean;
  split_audio?: boolean;
  wake_word?: WakeWordType;
  data?: string; // base64 audio
  text?: string; // polecenie rozpoznane w przeglądarce
}

export interface WsResult {
  type: 'result' | 'status' | 'error' | 'speech';
  audio_pending?: boolean;
  speech_text?: string;
  cost_usd?: number | null;
  saved_content?: string | null;
  search_results?: string;
  timings?: Record<string, number>;
  // result
  transcription?: string;
  intent?: Intent;
  category?: NoteCategory;
  response_text?: string;
  saved_id?: string;
  enrichment?: string;
  awaiting_reply?: boolean; // agent zadał pytanie – nasłuchuj odpowiedzi bez hasła
  open_view?: 'calendar' | 'notes' | 'costs' | 'admin' | null;
  view_filter?: 'all' | 'note' | NoteCategory | null;
  view_date?: string;
  ui_action?: string | null;
  search_query?: string | null;
  changed?: Array<'notes' | 'calendar' | 'costs'>; // widoki do odświeżenia
  audio?: string; // base64 MP3
  error?: string;
  // status
  message?: string;
}

export interface Note {
  id: string;
  created_at: string;
  category: NoteCategory;
  content: string;
  raw_transcription: string;
  enrichment?: string;
}

export interface NotesResponse {
  address: Note[];
  thought: Note[];
  task: Note[];
  event: Note[];
  general: Note[];
}

export interface CalendarEvent {
  is_task?: boolean;
  id: string;
  created_at: string;
  title: string;
  date: string;
  time?: string;
  description?: string;
  location?: string;
}

export interface CostEntry {
  timestamp: string;
  agent: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

export interface CostByAgent {
  calls: number;
  cost_usd: number;
}

export interface CostSummary {
  total_cost_usd: number;
  total_calls: number;
  total_input_tokens: number;
  total_output_tokens: number;
  by_agent: Record<string, CostByAgent>;
  recent: CostEntry[];
  model: string;
}

export const CATEGORY_CONFIG: Record<
  NoteCategory,
  { label: string; icon: string; color: string }
> = {
  address: { label: 'Adresy', icon: 'place', color: '#2B42EA' },
  thought: { label: 'Myśli', icon: 'lightbulb', color: '#5559AC' },
  task: { label: 'Zadania', icon: 'task_alt', color: '#222669' },
  event: { label: 'Wydarzenia', icon: 'event', color: '#D44321' },
  general: { label: 'Ogólne', icon: 'notes', color: '#5559AC' },
};
