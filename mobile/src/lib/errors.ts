/**
 * Turns database errors into messages a shopkeeper can act on.
 * The server raises coded messages (e.g. "CREDIT_BLOCKED: ...").
 */
export type AppErrorCode =
  | 'CREDIT_BLOCKED'
  | 'DUPLICATE_TID'
  | 'USER_NOT_FOUND'
  | 'NOT_ALLOWED'
  | 'OFFLINE'
  | 'UNKNOWN';

export class AppError extends Error {
  code: AppErrorCode;
  detail?: string;
  constructor(code: AppErrorCode, message: string, detail?: string) {
    super(message);
    this.code = code;
    this.detail = detail;
  }
}

type PgLikeError = { message?: string; code?: string; details?: string };

export function toAppError(err: unknown): AppError {
  if (err instanceof AppError) return err;
  const e = (err ?? {}) as PgLikeError;
  const msg = e.message ?? String(err);

  const coded = /^(CREDIT_BLOCKED|DUPLICATE_TID|USER_NOT_FOUND):\s*(.*)$/s.exec(msg);
  if (coded) return new AppError(coded[1] as AppErrorCode, coded[2], msg);
  if (e.code === '42501' || /not allowed|row-level security/i.test(msg)) {
    return new AppError('NOT_ALLOWED', 'You do not have permission to do this.', msg);
  }
  if (/network request failed|fetch failed|timed out/i.test(msg)) {
    return new AppError('OFFLINE', 'No internet connection. Your work is saved and will sync later.', msg);
  }
  return new AppError('UNKNOWN', msg, msg);
}
