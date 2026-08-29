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


const UNKNOWN_ERROR_MESSAGE = "Đã xảy ra lỗi không xác định";


function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}


function validationMessage(value: unknown): string | null {
  if (!isRecord(value) || typeof value.msg !== "string" || !value.msg.trim()) {
    return null;
  }

  const path = Array.isArray(value.loc)
    ? value.loc
      .filter((part, index) => !(index === 0 && part === "body"))
      .filter((part): part is string | number => typeof part === "string" || typeof part === "number")
      .join(".")
    : "";
  return path ? `${path}: ${value.msg}` : value.msg;
}


/** Đổi mọi hình dạng lỗi thường gặp thành text an toàn; tuyệt đối không stringify object. */
export function errorMessageFromUnknown(
  value: unknown,
  fallback = UNKNOWN_ERROR_MESSAGE,
): string {
  if (typeof value === "string") return value.trim() || fallback;
  if (value instanceof Error) return value.message.trim() || fallback;

  if (Array.isArray(value)) {
    const messages = value
      .map((item) => validationMessage(item) ?? errorMessageFromUnknown(item, ""))
      .filter(Boolean);
    return messages.join("; ") || fallback;
  }

  if (isRecord(value)) {
    const validation = validationMessage(value);
    if (validation) return validation;

    for (const key of ["message", "detail", "error"] as const) {
      if (!(key in value)) continue;
      const message = errorMessageFromUnknown(value[key], "");
      if (message) return message;
    }
  }

  return fallback;
}


export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  return new ApiError(
    response.status,
    errorMessageFromUnknown(body, response.statusText || UNKNOWN_ERROR_MESSAGE),
    isRecord(body?.error) && typeof body.error.code === "string" ? body.error.code : null,
  );
}
