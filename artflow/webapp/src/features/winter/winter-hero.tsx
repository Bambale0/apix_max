import { useEffect, useRef, useState, type ReactNode } from "react";
import { WinterSceneDecor } from "./winter-decor";

const HERO = import.meta.env.BASE_URL + "winter/hero.mp4";
const POSTER = import.meta.env.BASE_URL + "winter/hero.webp";
const ART = import.meta.env.BASE_URL + "winter/art/";
const RASTER = ["branch-left","branch-right","crystal-snow","butterfly"] as const;

// The approved scene is an independent media layer; all controls remain real DOM.
export function WinterHero({ reduced, english, children }: { reduced: boolean; english: boolean; children: ReactNode }) {
  const host = useRef<HTMLElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [visible, setVisible] = useState(true);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const [posterFailed, setPosterFailed] = useState(false);
  const [loadedArt, setLoadedArt] = useState<ReadonlySet<string>>(() => new Set());
  const [artFailed, setArtFailed] = useState(false);
  const [stillReady, setStillReady] = useState(false);
  const [stillFailed, setStillFailed] = useState(false);
  const [documentVisible, setDocumentVisible] = useState(() => !document.hidden);
  const rasterReady = loadedArt.size === RASTER.length && !artFailed;
  const showStill = (reduced || failed) && !stillFailed;
  const staticReady = showStill && stillReady;
  const markLoaded = (name: string) => setLoadedArt(previous => previous.has(name) ? previous : new Set([...previous, name]));
  useEffect(() => {
    const sync = () => setDocumentVisible(!document.hidden);
    document.addEventListener("visibilitychange", sync);
    sync();
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);
  useEffect(() => {
    if (!host.current || !("IntersectionObserver" in window)) return;
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: .01 });
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const media = video.current;
    if (!media) return;
    const sync = () => {
      if (visible && !document.hidden && !reduced) {
        void media.play().catch(() => undefined);
      } else media.pause();
    };
    sync();
    document.addEventListener("visibilitychange", sync);
    media.addEventListener("canplay", sync);
    return () => {
      document.removeEventListener("visibilitychange", sync);
      media.removeEventListener("canplay", sync);
      media.pause();
    };
  }, [visible, reduced, failed]);
  return <article ref={host} className="winter-hero" data-testid="winter-hero"
    data-winter-raster={rasterReady} data-winter-static={staticReady}
    data-winter-art-paused={!visible || !documentVisible || reduced}>
    <div className="winter-hero-art" aria-hidden="true">
      <img className="winter-landscape winter-landscape-left" src={ART + "landscape-left.webp"} alt="" decoding="async" />
      <img className="winter-landscape winter-landscape-right" src={ART + "landscape-right.webp"} alt="" decoding="async" />
      {!posterFailed && <img className="winter-hero-poster" src={POSTER} alt="" onError={() => setPosterFailed(true)} />}
      {!reduced && !failed && <video ref={video} className="winter-hero-video" data-winter-hero-video
        data-ready={ready} src={HERO} muted loop playsInline preload="auto" disablePictureInPicture
        onLoadedData={() => setReady(true)} onError={() => { setReady(false); setFailed(true); }} />}
      {showStill && <picture className="winter-approved-still" data-ready={stillReady}>
        <source media="(min-width: 601px)" srcSet={ART + "scene-desktop.webp"} />
        <img src={ART + "scene-mobile.webp"} alt="" onLoad={() => setStillReady(true)} onError={() => setStillFailed(true)} />
      </picture>}
    </div>
    <div className="winter-hero-shade" aria-hidden="true" />
    <WinterSceneDecor fallback={!rasterReady && !staticReady} />
    <span className="winter-raster-art" aria-hidden="true">
      <img className="winter-raster-left" src={ART + "branch-left.webp"} alt="" decoding="async" onLoad={() => markLoaded("branch-left")} onError={() => setArtFailed(true)} />
      <img className="winter-raster-right" src={ART + "branch-right.webp"} alt="" decoding="async" onLoad={() => markLoaded("branch-right")} onError={() => setArtFailed(true)} />
      <img className="winter-raster-crystals" src={ART + "crystal-snow.webp"} alt="" decoding="async" onLoad={() => markLoaded("crystal-snow")} onError={() => setArtFailed(true)} />
      <span className="winter-raster-butterfly"><img src={ART + "butterfly.webp"} alt="" decoding="async" onLoad={() => markLoaded("butterfly")} onError={() => setArtFailed(true)} /></span>
    </span>
    <header className="winter-hero-copy">
      <h1>{english ? "Happy New Year!" : "С Новым годом!"}</h1>
      <p>{english ? "Create magic with APIX" : "Создавай магию вместе с APIX"}</p>
    </header>
    <div className="winter-hero-actions">{children}</div>
  </article>;
}
