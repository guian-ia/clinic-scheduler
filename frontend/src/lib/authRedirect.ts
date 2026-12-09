const DEFAULT_REDIRECT_PATH = "/";

export function sanitizeRedirectPath(rawPath: string | null | undefined): string {
  if (!rawPath) {
    return DEFAULT_REDIRECT_PATH;
  }

  const trimmed = rawPath.trim();
  if (!trimmed.startsWith("/")) {
    return DEFAULT_REDIRECT_PATH;
  }

  // Block protocol-relative URLs (//evil.com), backslashes (/\evil.com), and control chars
  if (trimmed.startsWith("//") || trimmed.startsWith("/\\") || /[\r\n\0]/.test(trimmed)) {
    return DEFAULT_REDIRECT_PATH;
  }

  // Avoid redirect loops back to /login
  if (trimmed === "/login" || trimmed.startsWith("/login?")) {
    return DEFAULT_REDIRECT_PATH;
  }

  return trimmed;
}
