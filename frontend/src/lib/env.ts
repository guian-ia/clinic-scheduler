export function getApiBaseUrl(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL?.trim() ?? "";
  if (!raw) {
    return "";
  }
  return raw.replace(/\/+$/, "");
}

export function buildApiUrl(path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  let baseUrl = getApiBaseUrl();
  if (!baseUrl) {
    return normalizedPath;
  }

  // Evita duplicacao /api/v1/api/v1 quando NEXT_PUBLIC_API_URL ja inclui /api/v1
  if (
    baseUrl.endsWith("/api/v1") &&
    (normalizedPath === "/api/v1" || normalizedPath.startsWith("/api/v1/"))
  ) {
    baseUrl = baseUrl.slice(0, -"/api/v1".length);
  }

  return baseUrl ? `${baseUrl}${normalizedPath}` : normalizedPath;
}
