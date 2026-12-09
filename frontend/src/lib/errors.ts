export class ClientAppError extends Error {
  public readonly code: string;
  public readonly statusCode: number;

  public constructor(message: string, code = "unexpected_error", statusCode = 500) {
    super(message);
    this.name = "ClientAppError";
    this.code = code;
    this.statusCode = statusCode;
  }
}

export function normalizeClientError(error: unknown): string {
  if (error instanceof ClientAppError) {
    return error.message;
  }
  if (error instanceof Error && error.message.trim().length > 0) {
    return error.message;
  }
  return "Não foi possível concluir a operação. Tente novamente em instantes.";
}
