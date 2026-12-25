/** Public, non-sensitive rollout flag. Failure is normal Studio, never a stuck startup. */
export async function readWinterTheme(): Promise<boolean> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2500);
  try {
    const response = await fetch("/api/v1/theme/winter", {
      cache: "no-store", credentials: "same-origin", signal: controller.signal,
    });
    if (!response.ok) return false;
    const value: unknown = await response.json();
    return typeof value === "object" && value !== null && "enabled" in value && value.enabled === true;
  } catch {
    return false;
  } finally {
    clearTimeout(timeout);
  }
}
