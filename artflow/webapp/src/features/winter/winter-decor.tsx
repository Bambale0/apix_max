import { useEffect, useRef, useId, type RefObject } from "react";
import { winterFrames, WINTER_DURATION, type WinterTrack } from "./winter-motion";
import "./winter-decor.css";

const ART = import.meta.env.BASE_URL + "winter/art/";

const tracks = new Set<WinterTrack>(["snow", "sway", "twinkle", "orbit", "frost"]);
function useWinterMotion(ref: RefObject<HTMLSpanElement | null>, fallback = true) {
  useEffect(() => {
    const root = ref.current;
    if (!root || typeof Element.prototype.animate !== "function") return;
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = true;
    let animations: Animation[] = [];
    function sync() {
      if (preference.matches) {
        animations.forEach(a => a.cancel());
        animations = [];
        return;
      }
      if (!animations.length && root) {
        animations = Array.from(root.querySelectorAll<HTMLElement | SVGElement>("[data-winter-motion]")).flatMap(node => {
          const track = node.dataset.winterMotion as WinterTrack;
          if (!tracks.has(track)) return [];
          return [node.animate(winterFrames(track, Number(node.dataset.phase || 0)), {
            duration: WINTER_DURATION, iterations: Infinity, easing: "linear"
          })];
        });
      }
      animations.forEach(a => document.hidden || !visible ? a.pause() : a.play());
    }
    const observer = typeof IntersectionObserver === "function" ? new IntersectionObserver(entries => {
      visible = entries[0]?.isIntersecting ?? true;
      sync();
    }) : null;
    observer?.observe(root);
    preference.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    sync();
    return () => {
      observer?.disconnect();
      preference.removeEventListener("change", sync);
      document.removeEventListener("visibilitychange", sync);
      animations.forEach(a => a.cancel());
    };
  }, [ref, fallback]);
}

function Snowflake({ x, y, size }: {x: number; y: number; size: number}) {
  return <g transform={`translate(${x} ${y}) scale(${size})`} stroke="currentColor" strokeWidth="1.25" fill="none" strokeLinecap="round">
    {Array.from({length: 6}, (_, i) => <g key={i} transform={`rotate(${i * 60})`}>
      <path d="M0 0V-12 M0 -5L-3 -8 M0 -5L3 -8 M0 -9L-2 -11 M0 -9L2 -11"/>
    </g>)}
  </g>;
}

function WinterOrnament({x,y,length,r,color,phase}: {x:number;y:number;length:number;r:number;color:string;phase:number}) {
  const id=useId();
  const cy=y+length+r+7;
  return <g data-winter-ornament="" data-winter-motion="sway" data-phase={phase}
    style={{transformBox:"view-box",transformOrigin:`${x/220*100}% ${y/170*100}%`}}>
    <defs><radialGradient id={id} cx=".28" cy=".2" r=".9">
      <stop stopColor="#fff5ff"/><stop offset=".35" stopColor={color}/>
      <stop offset=".75" stopColor="#8b347e"/><stop offset="1" stopColor="#321139"/>
    </radialGradient></defs>
    <path d={`M${x} ${y}v${length}`} stroke="#f8d5ef" strokeWidth="1.25"/>
    <path d={`M${x} ${y+length}c-14-12-19 0 0 6 19-6 14-18 0-6`} fill="#d94db2" stroke="#ffd1ed"/>
    <rect x={x-5} y={y+length+2} width="10" height="7" rx="2" fill="#f3d9bb"/>
    <circle cx={x} cy={cy} r={r} fill={`url(#${id})`} stroke="#ffe0f7" strokeWidth="1.1"/>
    <ellipse cx={x-r*.36} cy={cy-r*.44} rx={r*.29} ry={r*.11} fill="#fff" opacity=".8" transform={`rotate(-38 ${x-r*.36} ${cy-r*.44})`}/>
    <g color="#fff4ff" data-winter-motion="frost" data-phase={phase}><Snowflake x={x} y={cy} size={r/18}/></g>
  </g>;
}

export function WinterSnowField() {
  const ref = useRef<HTMLSpanElement>(null);
  useWinterMotion(ref);
  return <span ref={ref} className="winter-snow-field" data-testid="winter-snow-field" aria-hidden="true">
    <img className="winter-snow-texture" src={ART + "snow-field.webp"} alt="" decoding="async" />
    {Array.from({length:32},(_,i)=><span key={i} className="winter-flake winter-field-flake" data-winter-motion="snow" data-phase={i/32}
      style={{left:`${(i*37+7)%99}%`,top:`${(i*19+3)%100}%`,width:i%5===0?18:i%3===0?12:5}}>
      {i%3===0 ? <svg viewBox="0 0 28 28"><Snowflake x={14} y={14} size={1}/></svg> : <i/>}
    </span>)}
  </span>;
}

export function WinterNavFrost() {
  const ref = useRef<HTMLSpanElement>(null);
  useWinterMotion(ref);
  return <span className="winter-nav-frost-layer" aria-hidden="true" ref={ref}>
    <img className="winter-nav-frost" src={ART + "nav-frost.webp"} alt="" decoding="async" data-winter-motion="frost" />
  </span>;
}

export function WinterSceneDecor({ fallback = true }: { fallback?: boolean }) {
  const ref = useRef<HTMLSpanElement>(null);
  const id = useId();
  useWinterMotion(ref, fallback);
  return <span ref={ref} className="winter-scene-decor" aria-hidden="true" data-testid="winter-scene-decor">
    {fallback && <><svg className="winter-bough" viewBox="0 0 220 170">
      <defs>
        <linearGradient id={id+"needle"} x1="0" x2="1" y1="0" y2="1"><stop stopColor="#f5d2ff"/><stop offset=".45" stopColor="#8e6eaf"/><stop offset="1" stopColor="#321847"/></linearGradient>
        <radialGradient id={id+"glass"} cx=".32" cy=".2" r=".82"><stop stopColor="#fff0ff" stopOpacity=".94"/><stop offset=".28" stopColor="#ec94ff" stopOpacity=".6"/><stop offset=".72" stopColor="#79257d" stopOpacity=".8"/><stop offset="1" stopColor="#30133d"/></radialGradient>
      </defs>
      <g fill="none" strokeLinecap="round">
        {Array.from({length:5}, (_,b) => {
          const angle=8+b*12, len=102-b*9;
          return <g key={b} transform={`translate(${b*6} ${-6+b*8}) rotate(${angle})`}>
            <path d={`M-12 0 H${len+12}`} stroke="#72537c" strokeWidth="4"/>
            {Array.from({length:21},(_,i)=> {
              const x=i*len/21, d=27*(1-i/25);
              return <g key={i} stroke={`url(#${id}needle)`} strokeWidth={2-i*.025}><path d={`M${x} 0 q10 -4 23 -${d} M${x} 0 q10 4 23 ${d}`}/></g>
            })}
          </g>
        })}
      </g>
      {[
        {x:38,y:30,length:43,r:14,color:"#e9a1fa",phase:.1},
        {x:84,y:34,length:44,r:23,color:"#ec94ff",phase:.36},
        {x:137,y:45,length:29,r:17,color:"#ffd5f4",phase:.68},
      ].map(o => <WinterOrnament key={o.x} {...o} />)}
      {Array.from({length:14},(_,i)=><circle key={i} className="winter-light" data-winter-motion="twinkle" data-phase={i/9} cx={12+i*9} cy={12+Math.sin(i*.65)*8+i*3} r="2.6" fill={i%3===0?"#fff1c8":"#ff8ade"}/>)}
    </svg>
    <svg className="winter-bough winter-bough-right" viewBox="0 0 220 170">
      <g transform="translate(220 0) scale(-1 1)" strokeLinecap="round" fill="none">
        {Array.from({length:5}, (_,b) => {
          const len=112-b*11;
          return <g key={b} transform={`translate(${b*6} ${b*7-7}) rotate(${12+b*13})`}>
            <path d={`M-12 0 H${len+12}`} stroke="#72537c" strokeWidth="4"/>
            {Array.from({length:20},(_,i) => {
              const x=i*len/20, d=27*(1-i/24);
              return <path key={i} d={`M${x} 0 q10 -4 23 -${d} M${x} 0 q10 4 23 ${d}`} stroke={`url(#${id}needle)`} strokeWidth={2-i*.025}/>;
            })}
          </g>;
        })}
      </g>
      <WinterOrnament x={173} y={28} length={45} r={20} color="#f0b3e8" phase={.24}/>
      <WinterOrnament x={112} y={40} length={35} r={15} color="#b9a2ff" phase={.77}/>
      {Array.from({length:12},(_,i)=><circle key={i} className="winter-light" data-winter-motion="twinkle" data-phase={i/12} cx={210-i*10} cy={11+i*3} r="2.5" fill={i%3===0?"#fff1c8":"#ff8ade"}/>)}
    </svg>
    <svg className="winter-crystals" viewBox="0 0 100 120">
      <defs><linearGradient id={id+"ice"} x1="0" x2="1" y1="0" y2="1"><stop stopColor="#ffe5ff"/><stop offset=".4" stopColor="#ce78f8"/><stop offset="1" stopColor="#592583" stopOpacity=".6"/></linearGradient></defs>
      <g data-winter-motion="twinkle" data-phase=".45" className="winter-crystal-shine">
        {[[14,20,45],[48,7,92],[77,27,64]].map(([x,y,h],i)=><g key={i} transform={`translate(${x} ${y})`}><path d={`M0 16L12 0 24 16 24 ${h} 0 ${h}Z`} fill={`url(#${id}ice)`} stroke="#eac4ff"/><path d={`M12 0V${h} M0 16L12 25 24 16`} stroke="#fff1ff" strokeOpacity=".7" fill="none"/></g>)}
      </g>
    </svg>
    </>}
    {Array.from({length:24},(_,i)=><span key={i} className="winter-flake" data-winter-motion="snow" data-phase={i/24} style={{left:`${(i*37+9)%96}%`,top:`${(i*23+9)%90}%`,width: i%3===0?18:9}}>
      <svg viewBox="0 0 28 28"><Snowflake x={14} y={14} size={1}/></svg>
    </span>)}
  </span>;
}

export function WinterCardFrost() {
  const ref = useRef<HTMLSpanElement>(null);
  useWinterMotion(ref);
  return <span className="winter-card-frost" aria-hidden="true" ref={ref}>
    <svg viewBox="0 0 100 80" preserveAspectRatio="none" data-winter-motion="frost"><g color="#f0c9ff"><Snowflake x={7} y={7} size={1.6}/><Snowflake x={89} y={13} size={.85}/><Snowflake x={94} y={73} size={1.1}/></g></svg>
  </span>;
}

export function WinterCreateOrbit() {
  const ref = useRef<HTMLSpanElement>(null);
  useWinterMotion(ref);
  return <span className="winter-create-orbit" aria-hidden="true" ref={ref}>
    <svg viewBox="0 0 80 80" data-winter-motion="orbit">
      <ellipse cx="40" cy="40" rx="36" ry="22" transform="rotate(-24 40 40)" fill="none" stroke="#fcb4ff" strokeWidth="1.1" strokeDasharray="84 40" />
      <ellipse cx="40" cy="40" rx="35" ry="23" transform="rotate(32 40 40)" fill="none" stroke="#dc68f7" strokeWidth=".8" />
      <circle cx="68" cy="19" r="2.5" fill="#fff0ff"/>
    </svg>
  </span>;
}
