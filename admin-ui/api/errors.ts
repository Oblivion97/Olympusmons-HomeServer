import type { ApiErrorBody } from './types';

/**
 * Client-side API problem. The wire envelope `{ error: { code, message,
 * details } }` is ADOPTED by the integrated API (controlplane/models.py
 * `ErrorResponse`; controlplane/README.md §2). Codes mirror the published
 * contract exception names plus the API's transport codes (api/types.ts
 * `API_ERROR_CODES`). The UI renders `code` + `message` verbatim — failure
 * states are never hidden (A6 role rule: "hide uncertainty" is forbidden).
 * `contract_violation` stays a CLIENT-side guard code: the API never emits it.
 */
export class ApiProblem extends Error {
  readonly code: string;
  readonly details?: unknown;
  /** HTTP status, when the problem came from an HTTP response. */
  readonly status?: number;

  constructor(code: string, message: string, options?: { details?: unknown; status?: number }) {
    super(message);
    this.name = 'ApiProblem';
    this.code = code;
    if (options?.details !== undefined) this.details = options.details;
    if (options?.status !== undefined) this.status = options.status;
  }
}

/** Best-effort parse of an API error body `{ error: { code, message } }`. */
export function problemFromErrorBody(
  status: number,
  bodyText: string,
): ApiProblem {
  let code = 'internal';
  let message = `HTTP ${status}`;
  let details: unknown = undefined;
  try {
    const parsed = JSON.parse(bodyText) as Partial<ApiErrorBody>;
    if (parsed.error && typeof parsed.error === 'object') {
      if (typeof parsed.error.code === 'string') code = parsed.error.code;
      if (typeof parsed.error.message === 'string') message = parsed.error.message;
      if (parsed.error.details !== undefined) details = parsed.error.details;
    }
  } catch {
    // Non-JSON error body: keep the HTTP-status fallback above.
    details = bodyText.slice(0, 500);
  }
  return new ApiProblem(code, message, { details, status });
}

/** Guard-failure problem: a response did not match the published shape. */
export function contractViolation(detail: string): ApiProblem {
  return new ApiProblem('contract_violation', `Response does not match the contract shape: ${detail}`);
}

export function isApiProblem(value: unknown): value is ApiProblem {
  return value instanceof ApiProblem;
}
