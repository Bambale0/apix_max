// One cycle = 150 sampled states at 30 Hz, plus the identical endpoint.
export const WINTER_FPS = 30;
export const WINTER_FRAMES = 150;
export const WINTER_DURATION = WINTER_FRAMES / WINTER_FPS * 1000;
export type WinterTrack = "snow" | "sway" | "twinkle" | "orbit" | "frost";

export function winterFrames(track: WinterTrack, phase = 0): Keyframe[] {
  return Array.from({ length: WINTER_FRAMES + 1 }, (_, index) => {
    const t = (index === WINTER_FRAMES ? 0 : index / WINTER_FRAMES) + phase;
    const wave = Math.sin(t * Math.PI * 2);
    const pulse = (wave + 1) / 2;
    const offset = index / WINTER_FRAMES;
    if (track === "snow") {
      const progress = ((t % 1) + 1) % 1;
      return { offset, transform: `translate3d(${(wave * 10).toFixed(3)}px,${((progress - .5) * 92).toFixed(3)}px,0) rotate(${(wave * 16).toFixed(3)}deg)`, opacity: Math.sin(progress * Math.PI) * .75 };
    }
    if (track === "sway") return { offset, transform: `rotate(${(wave * 4).toFixed(3)}deg)` };
    if (track === "orbit") return { offset, transform: `rotate(${((index === WINTER_FRAMES ? 1 : index / WINTER_FRAMES) * 360 + phase * 360).toFixed(3)}deg)`, opacity: .8 + .2 * pulse };
    if (track === "frost") return { offset, opacity: .3 + .55 * pulse };
    return { offset, opacity: .38 + .62 * pulse, transform: `scale(${(.93 + .07 * pulse).toFixed(3)})` };
  });
}
