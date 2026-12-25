export const OPEN_CURATED_HAPPYWAN = "apix:open-curated-happywan";

export function reopenCuratedHappyWan(trend: number, generation: number) {
  if (!Number.isSafeInteger(trend) || trend === 0 || !Number.isSafeInteger(generation) || generation < 1) return;
  window.dispatchEvent(new CustomEvent(OPEN_CURATED_HAPPYWAN, { detail: { trend, generation } }));
}
