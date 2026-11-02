// Calls the API; never throws. Errors keep the API's English text (the page translates
// them when it shows them, see i18n/apiMessages.ts).
export type ApiResult<T> =
  | { ok: true; status: number; data: T }
  | { ok: false; status: number; errors: string[] };

export const NO_CONNECTION = "no connection to the server";

export async function api<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<ApiResult<T>> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    return { ok: false, status: 0, errors: [NO_CONNECTION] };
  }
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    return { ok: false, status: response.status, errors: [`HTTP ${response.status}`] };
  }
  if (response.ok) return { ok: true, status: response.status, data: data as T };
  const errors = (data as { errors?: unknown }).errors;
  return {
    ok: false,
    status: response.status,
    errors: Array.isArray(errors) ? errors.map(String) : [`HTTP ${response.status}`],
  };
}
