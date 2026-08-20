export class ApiError extends Error {
  status: number;
  code: string | null;

  constructor(
    status: number,
    message: string,
    code: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}


export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  return new ApiError(
    response.status,
    String(body?.error?.message ?? body?.detail ?? response.statusText),
    typeof body?.error?.code === "string" ? body.error.code : null,
  );
}
