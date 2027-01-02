import { ArrowRight, Bot, Film, Flame, ImageIcon, Library, LifeBuoy, Orbit, Shapes, Sparkles, WandSparkles } from "lucide-react";
import { usePrivateMediaSource } from "@/lib/private-media";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { WinterHero } from "@/features/winter/winter-hero";
import { WinterCardFrost } from "@/features/winter/winter-decor";
import { CreationArt } from "@/components/creation-art";
import { openTrendRunner } from "@/features/trend-runner";
import { cardPreview } from "@/features/feed-screen";
import {SharedHomeWorks} from "@/components/shared-feed-gallery";
import type { MiniAppApi } from "@/lib/api";
import { hasDraftInput } from "@/lib/draft-storage";
import { readStudioBalance } from "@/lib/studio-balance";
import { firstMedia, formatRelativeDate, generationStatusLabel, safeExternalUrl } from "@/lib/utils";
import type { AppTab, BootstrapData, FeedItem, GenerationDraft, GenerationTask } from "@/lib/types";
import type { PreviewDraft } from "@/features/model-preview-screen";

interface HomeProps {
  winter?: boolean;
  api: MiniAppApi;
  data: BootstrapData;
  drafts: GenerationDraft[];
  testDrafts?:{image?:PreviewDraft;video?:PreviewDraft};
  onPinterest?:()=>void;
  onNavigate: (tab: AppTab) => void;
  onResume: (tab: AppTab) => void;
  onTask: (task: GenerationTask) => void;
  onFeedItem: (item: FeedItem) => void;
}

const tasks = [
  { tab: "photo", title: "Создать фото", text: "Из описания или вашего снимка", Icon: ImageIcon },
  { tab: "video", title: "Оживить фото", text: "Создать видео и добавить движение", Icon: Film },
  { tab: "assistant", title: "AI-помощник", text: "Идеи, тексты и помощь с заданием", Icon: Bot },
] as const;

const homeLaunchers = [
  { tab: "photo", title: "Создать фото", Icon: ImageIcon },
  { tab: "video", title: "Оживить фото", Icon: Film },
  { tab: "assistant", title: "AI-помощник", Icon: Bot },
  { tab: "models", title: "Все нейросети", Icon: Shapes },
  { tab: "services", title: "Инструменты", Icon: WandSparkles },
] as const;

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(query.matches);
    sync();
    if (typeof query.addEventListener === "function") query.addEventListener("change", sync);
    else query.addListener(sync);
    return () => {
      if (typeof query.removeEventListener === "function") query.removeEventListener("change", sync);
      else query.removeListener(sync);
    };
  }, []);
  return reduced;
}

function useViewportVisibility(enabled: boolean) {
  const ref = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!enabled || !element) { setVisible(false); return; }
    if (typeof IntersectionObserver === "function") {
      const observer = new IntersectionObserver(([entry]) => setVisible(Boolean(entry?.isIntersecting && entry.intersectionRatio > 0)), { root: null, threshold: 0.01 });
      observer.observe(element);
      return () => observer.disconnect();
    }
    const update = () => {
      const rect = element.getBoundingClientRect();
      setVisible(rect.bottom > 0 && rect.right > 0 && rect.top < window.innerHeight && rect.left < window.innerWidth);
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, { capture: true, passive: true });
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [enabled]);
  return { ref, visible };
}

function HomeThumbnail({ url, kind, reducedMotion, poster, fallback = null }: { url?: string | null; kind: "image" | "video"; reducedMotion: boolean; poster?: string; fallback?: ReactNode }) {
  const src = usePrivateMediaSource(safeExternalUrl(url),kind==="image");
  const [failed, setFailed] = useState("");
  const active = kind === "video" && Boolean(src) && failed !== src;
  const { ref: frameRef, visible } = useViewportVisibility(active);
  const videoRef = useRef<HTMLVideoElement>(null);
  const shouldPlay = active && visible && !reducedMotion;
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (!shouldPlay) { video.pause(); return; }
    let current = true;
    const play = () => {
      if (!current || !video.isConnected) return;
      void video.play().catch(() => undefined);
    };
    video.addEventListener("canplay", play);
    if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) play();
    return () => {
      current = false;
      video.removeEventListener("canplay", play);
      video.pause();
    };
  }, [shouldPlay, visible]);
  if (!src || failed === src) return <>{fallback}</>;
  return kind === "video"
    ? <span ref={frameRef} className="lilac-video-frame" aria-hidden="true" data-apix-home-preview-frame="">
        {visible && <video ref={videoRef} src={src} poster={poster || undefined} muted loop playsInline autoPlay={shouldPlay}
          preload="metadata" data-apix-home-preview=""
          onError={event => { if (event.currentTarget.isConnected && event.currentTarget.error) setFailed(src); }} />}
      </span>
    : <img src={src} alt="" loading="lazy" onError={() => setFailed(src)} />;
}

const HOME_TOP_WORKS_LIMIT = 8;

function WinterTopWorks({ api, en, reducedMotion, onNavigate, onFeedItem }: {
  api: MiniAppApi;
  en: boolean;
  reducedMotion: boolean;
  onNavigate: (tab: AppTab) => void;
  onFeedItem: (item: FeedItem) => void;
}) {
  const [items, setItems] = useState<FeedItem[]>([]);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setState("loading");
    // This is the server's top feed, not the current feed filter or admin trends.
    void api.getFeed("top", HOME_TOP_WORKS_LIMIT, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      const seen = new Set<number>();
      setItems(result.filter(item => {
        if (seen.has(item.id) || !cardPreview(item).url) return false;
        seen.add(item.id);
        return true;
      }).slice(0, HOME_TOP_WORKS_LIMIT));
      setState("ready");
    }).catch(() => {
      if (controller.signal.aborted) return;
      setItems([]);
      setState("error");
      console.warn("[apix:home] ranked feed refresh failed");
    });
    return () => controller.abort();
  }, [api, attempt]);

  return <section aria-busy={state === "loading"}>
    <div className="lilac-section-title"><h2><Flame size={21} aria-hidden="true" />{en ? "Top works" : "Топовые работы"}</h2><button onClick={() => onNavigate("feed")}>{en ? "Full feed" : "Вся лента"} <ArrowRight size={15} /></button></div>
    {state === "loading" ? <div className="lilac-empty" role="status"><p>{en ? "Loading top works…" : "Загружаем топовые работы…"}</p></div>
      : state === "error" ? <div className="lilac-empty" role="alert"><p>{en ? "Could not load top works." : "Не удалось загрузить топовые работы."}</p><button className="lilac-primary" onClick={() => setAttempt(current => current + 1)}>{en ? "Retry" : "Повторить загрузку"}</button></div>
      : items.length ? <div className="lilac-preview-rail">{items.map(item => {
        const preview = cardPreview(item);
        const author = item.author || item.model;
        const kind = preview.video ? (en ? "Video" : "Видео") : (en ? "Photo" : "Фото");
        return <button key={item.id} type="button" onClick={() => onFeedItem(item)} aria-label={`${author} · ${kind}`}>
          <HomeThumbnail url={preview.url} poster={preview.poster} kind={preview.video ? "video" : "image"} reducedMotion={reducedMotion} fallback={preview.video ? <Film size={32} /> : <ImageIcon size={32} />} />
          <strong>{author}</strong><small>{kind}{typeof item.likes_count === "number" && Number.isInteger(item.likes_count) && item.likes_count >= 0 ? ` · ♥ ${item.likes_count}` : ""}</small>
        </button>;
      })}</div> : <div className="lilac-empty" role="status"><Sparkles /><p>{en ? "No top works yet." : "Топовых работ пока нет."}</p></div>}
  </section>;
}

export function LilacHome({ api, data, drafts, testDrafts, onPinterest, onNavigate, onResume, onTask, onFeedItem, winter = false }: HomeProps) {
  const photoPreview = safeExternalUrl(data.feed.find(item => item.gen_type === "image")?.preview_url);
  const trendPreview = safeExternalUrl(data.trends.find(item => item.kind === "video")?.preview_url);
  const testMode=data.user.test_model_previews!==undefined;
  const saved = testMode?[]:drafts.filter(hasDraftInput);
  const reducedMotion = useReducedMotion();
  const en = data.user.language === "en";
  return <div className="lilac-page lilac-home" data-winter-home={winter ? "" : undefined}>
    {testMode&&<p className="lilac-note" role="status">Тестовый режим: выбирайте модели и параметры. Платный запуск пока закрыт.</p>}
    {!testMode && data.user.credits === 0 && <div className="lilac-row"><span><strong>Баланс пока 0</strong><small>Можно выбрать пример и добавить фото. Перед платным запуском пополните баланс.</small></span><button className="lilac-primary" onClick={() => readStudioBalance()?.onOpen()}>Пополнить</button></div>}
    {winter ? <WinterHero reduced={reducedMotion} english={en}>
      <nav className="winter-primary-grid" aria-label="Быстрый запуск">
      {homeLaunchers.slice(0,3).map(({ tab, title, Icon }, i) => <button type="button" key={tab} aria-label={title} onClick={() => onNavigate(tab)}>
        <WinterCardFrost /><Icon className="winter-action-icon" aria-hidden="true" />
        <strong>{(en ? ["Photo","Video","Assistant"] : ["Фото","Видео","Помощник"])[i]}</strong>
        <small>{(en ? ["Create an image","Animate your idea","Ideas and text"] : ["Создать образ","Оживить идею","Идеи и тексты"])[i]}</small>
      </button>)}
    </nav>
    </WinterHero> : <section className="lilac-showcase" aria-label="Витрина APIX">
      <article className="lilac-showcase-hero" role="group" aria-label="Главный сценарий">
        <HomeThumbnail url={photoPreview} kind="image" reducedMotion={reducedMotion}
          fallback={<span className="lilac-hero-fallback" aria-hidden="true"><Sparkles /><i /><i /></span>} />
        <span className="lilac-showcase-shade" aria-hidden="true" />
        <header className="lilac-showcase-copy">
          <span>Ваша творческая студия</span>
          <h1>Что создадим сегодня?</h1>
          <p>Добавьте идею или фото — с настройками поможем.</p>
        </header>
        <button type="button" className="lilac-showcase-cta" aria-label="Создать фото — главный сценарий" onClick={() => onNavigate("photo")}>
          Создать <ArrowRight aria-hidden="true" />
        </button>
      </article>
      <div className="lilac-promo-grid">
        <button type="button" className="lilac-promo lilac-promo-trends" aria-label="По шаблону" onClick={() => onNavigate("trends")}>
          <HomeThumbnail url={trendPreview} kind="video" reducedMotion={reducedMotion}
            fallback={<span className="lilac-promo-fallback" aria-hidden="true"><Sparkles /><Orbit /><i /></span>} />
          <span className="lilac-promo-shade" aria-hidden="true" />
          <span className="lilac-promo-copy"><small>Готовые сценарии</small><strong>Тренды</strong><span>Повторить образ</span></span>
        </button>
        <button type="button" className="lilac-promo lilac-promo-help" aria-label="Открыть помощь" onClick={() => onNavigate("help")}>
          <span className="lilac-help-orbit" aria-hidden="true"><LifeBuoy /><i /></span>
          <span className="lilac-promo-copy"><small>APIX Studio</small><strong>Мы рядом</strong><span>Центр помощи</span></span>
        </button>
      </div>
      <span className="lilac-showcase-dots" aria-hidden="true"><i /><i /><i /><i /></span>
    </section>}
    {!winter ? <nav className="lilac-service-grid" aria-label="Быстрый запуск">
      {homeLaunchers.map(({ tab, title, Icon }) => <button type="button" key={tab} aria-label={title} onClick={() => onNavigate(tab)}>
        <span className="lilac-service-icon">{tab === "video"
          ? <HomeThumbnail url={trendPreview} kind="video" reducedMotion={reducedMotion} fallback={<Icon aria-hidden="true" />} />
          : <Icon aria-hidden="true" />}</span>
        <span>{title}</span>
      </button>)}
    </nav> : null}
    {onPinterest&&<button type="button" className="lilac-row" onClick={onPinterest}><span className="lilac-mini-icon"><Sparkles/></span><span><strong>📌 Pinterest</strong><small>Повтори сцену со своей внешностью</small></span><ArrowRight size={18}/></button>}
    {testMode&&testDrafts&&(testDrafts.image||testDrafts.video)&&<section><div className="lilac-section-title"><h2>Продолжить черновик</h2></div>
      {(["image","video"] as const).map(kind=>{
        const draft=testDrafts[kind];if(!draft)return null;
        return <button className="lilac-row" key={kind} onClick={()=>onResume(kind==="image"?"photo":"video")}><span className="lilac-mini-icon"><Orbit/></span><span><strong>{kind==="image"?"Фото":"Видео"}</strong><small>{draft.prompt.trim()||data.user.test_model_previews?.find(m=>m.key===draft.model)?.display_name||"Настройки модели"}</small></span><ArrowRight size={18}/></button>;
      })}<p className="lilac-note">Тестовые черновики сохраняются в этой сессии.</p></section>}
    {saved.length > 0 && <section><div className="lilac-section-title"><h2>Продолжить черновик</h2></div>
      {saved.map(draft => <button className="lilac-row" key={draft.kind} onClick={() => onResume(draft.kind === "image" ? "photo" : draft.kind)}>
        <span className="lilac-mini-icon"><Orbit /></span><span><strong>{draft.kind === "image" ? "Фото" : draft.kind === "video" ? "Видео" : "Движение"}</strong><small>{draft.prompt.trim() || "Материалы уже добавлены"}</small></span><ArrowRight size={18} />
      </button>)}<p className="lilac-note">Черновики сохраняются в этой вкладке браузера.</p></section>}
    {data.user.canonical_feed_shared === true ? <SharedHomeWorks key={data.user.id} api={api} onFeed={()=>onNavigate("feed")}/> : winter ? <WinterTopWorks key={data.user.id} api={api} en={en} reducedMotion={reducedMotion} onNavigate={onNavigate} onFeedItem={onFeedItem} /> : <section><div className="lilac-section-title"><h2>Повторить готовый пример</h2><button onClick={() => onNavigate("trends")}>Все шаблоны <ArrowRight size={15} /></button></div><p className="lilac-note">Выберите пример, добавьте свои материалы и подтвердите стоимость.</p>
      {data.trends.length ? <div className="lilac-preview-rail">{data.trends.slice(0, 8).map(trend => <button key={trend.id} onClick={() => openTrendRunner(trend)}>
        <HomeThumbnail url={trend.preview_url} kind={trend.kind} reducedMotion={reducedMotion} fallback={<Sparkles size={32} />} />
        <strong>{trend.title}</strong><small>{trend.kind === "video" ? "Видео" : "Фото"}</small>
      </button>)}</div> : <div className="lilac-empty"><Sparkles /><p>Готовых сценариев пока нет. Можно начать со своей идеи.</p><button className="lilac-primary" onClick={() => onNavigate("photo")}>Создать первое фото</button></div>}
    </section>}
    {winter && <nav className="winter-secondary-grid" aria-label={en ? "More tools" : "Другие инструменты"}>
      {homeLaunchers.slice(3).map(({ tab, title, Icon }) => <button type="button" key={tab} onClick={() => onNavigate(tab)}><Icon aria-hidden="true" />{title}</button>)}
      <button type="button" onClick={() => onNavigate("feed")}><ImageIcon aria-hidden="true" />Лента</button>
      <button type="button" onClick={() => onNavigate("ideas")}><Sparkles aria-hidden="true" />Идеи</button>
      <button type="button" onClick={() => onNavigate("help")}><LifeBuoy aria-hidden="true" />Помощь</button>
    </nav>}
    <section><div className="lilac-section-title"><h2>Последние работы</h2><button onClick={() => onNavigate("works")}>Все проекты <ArrowRight size={15} /></button></div>
      {data.recentTasks.length ? data.recentTasks.slice(0, 3).map(task => <button key={task.id} className="lilac-row" onClick={() => onTask(task)}>
        <span className="lilac-mini-preview"><HomeThumbnail url={task.gen_type === "image" ? firstMedia(task) : undefined} kind={task.gen_type === "image" ? "image" : "video"} reducedMotion={reducedMotion} fallback={task.gen_type === "image" ? <ImageIcon /> : <Film />} /></span>
        <span><strong>{task.prompt_hidden || task.prompt_actions_allowed === false ? "Работа по шаблону" : task.prompt || task.model}</strong><small>{generationStatusLabel(task.status)} · {formatRelativeDate(task.created_at)}</small></span><ArrowRight size={18} />
      </button>) : <p className="lilac-note">Здесь появятся ваши фото и видео после первого запуска.</p>}
    </section>
    <div className="lilac-two-links"><button onClick={() => onNavigate("library")}><Library /> Библиотека промптов</button><button onClick={() => onNavigate("help")}><LifeBuoy /> Как начать</button></div>
  </div>;
}

export function LilacCreate({ onNavigate, testMode=false, onPinterest }: { onNavigate: (tab: AppTab) => void; testMode?:boolean;onPinterest?:()=>void }) {
  const featured = tasks.filter(task => task.tab === "photo" || task.tab === "video");
  const tools = [...tasks.filter(task => task.tab !== "photo" && task.tab !== "video"), { tab: "services", title: "Инструменты", text: "Промпт по фото и видео", Icon: WandSparkles }];
  return <div className="lilac-page creation-menu">
    <header className="creation-menu-header"><h1>Какой результат нужен?</h1><p>Выберите задачу. Идею и материалы добавите в редакторе.</p></header>
    <div className="creation-featured">{featured.map(({ tab, title, text }) => <button type="button" key={tab} className="creation-choice apix-focus-ring" onClick={() => onNavigate(tab)}>
      <span className="creation-choice-visual"><CreationArt kind={tab} /></span>
      <span className="creation-choice-copy"><strong>{title}</strong><span>{text}</span></span>
    </button>)}</div>
    <div className="creation-tools">{tools.map(({ tab, title, text, Icon }) => <button type="button" key={tab} className="creation-tool apix-focus-ring" onClick={() => onNavigate(tab as AppTab)}>
      <span className="creation-tool-icon"><Icon aria-hidden="true" /></span>
      <span className="creation-tool-copy"><strong>{title}</strong><span>{text}</span></span>
    </button>)}</div>
    {onPinterest&&<button type="button" className="creation-tool apix-focus-ring" onClick={onPinterest}><span className="creation-tool-icon"><Sparkles/></span><span className="creation-tool-copy"><strong>📌 Pinterest</strong><span>Повтори сцену со своей внешностью</span></span></button>}
    <div className="creation-shortcuts">
      <button type="button" className="creation-shortcut apix-focus-ring" onClick={() => onNavigate("trends")}><Sparkles aria-hidden="true" /><span><strong>Повторить готовый пример</strong><small>Выберите образец и добавьте свои материалы</small></span></button>
      <button type="button" className="creation-shortcut apix-focus-ring" onClick={() => onNavigate("models")}><Shapes aria-hidden="true" /><span><strong>Выбрать нейросеть</strong><small>{testMode?"Возможности и тестовые параметры":"Возможности, параметры и текущая стоимость"}</small></span></button>
    </div>
  </div>;
}

export function LilacIdeas({ onNavigate }: { onNavigate: (tab: AppTab) => void }) {
  return <div className="lilac-page"><header className="lilac-title"><p>Вдохновение</p><h1>Найдите свою идею</h1><span>Повторяйте готовые сценарии и создавайте свои версии.</span></header>
    {[
      { tab: "trends", Icon: Sparkles, title: "Шаблоны и тренды", text: "Выберите образец и добавьте свои материалы" },
      { tab: "feed", Icon: ImageIcon, title: "Лента работ", text: "Фото, видео и повтор со своими исходниками" },
      { tab: "library", Icon: Library, title: "Библиотека промптов", text: "Готовые задания и ваши публикации" },
    ].map(({ tab, Icon, title, text }) => <button aria-label={title} className="lilac-row lilac-idea-row" key={tab} onClick={() => onNavigate(tab as AppTab)}><span className="lilac-mini-icon"><Icon /></span><span><strong>{title}</strong><small>{text}</small></span><ArrowRight /></button>)}
  </div>;
}
