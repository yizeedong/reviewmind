// 前端与后端的唯一契约。后端字段变了，只改这个文件。
export type Cell = string | number | boolean | null;

export type AskResult = {
  ok: boolean;
  question: string;
  conclusion: string;
  sql: string | null;
  columns: string[];
  rows: Cell[][];
  latency_ms: number;
  tokens: number;
  rounds: number;
  error: string | null;
  guard_notes: string[];
};

export type Health = {
  ok: boolean;
  agent_loaded: boolean;
  import_error: string | null;
  auth_required: boolean;
};
