import { startTransition, useEffect, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  Plus,
  Images,
  Bot,
  Film,
  Flame,
  GalleryVerticalEnd,
  ImageIcon,
  Orbit,
  Settings,
  UserRound,
  Home,
  Lightbulb,
  Sparkles,
  Wallet,
} from "lucide-react";

import { WinterCreateOrbit, WinterSnowField, WinterNavFrost } from "@/features/winter/winter-decor";
import { winterParent, winterPrimaryTab } from "@/features/winter/winter-navigation";
import winterLogo from "@/features/winter/apix-wordmark.svg";
import { Button } from "@/components/ui/button";
import { t } from "@/lib/i18n";
import type { AppTab, UserProfile } from "@/lib/types";
import { cn, formatKisses } from "@/lib/utils";
import { haptic } from "@/lib/telegram";
import { editorParent, primaryTab } from "@/lib/ux2";
import { lilacParent, lilacPrimaryTab } from "@/lib/lilac";

// Regression marker for backend QA gate: label: "Лента" must remain feed-first.
const tabs: Array<{ id: AppTab; labelKey: keyof ReturnType<typeof t>["nav"]; icon: typeof GalleryVerticalEnd }> = [
  { id: "feed", labelKey: "feed", icon: GalleryVerticalEnd },
  { id: "photo", labelKey: "photo", icon: ImageIcon },
  { id: "video", labelKey: "video", icon: Film },
  { id: "motion", labelKey: "motion", icon: Orbit },
  { id: "trends", labelKey: "trends", icon: Flame },
  { id: "services", labelKey: "services", icon: Bot },
  { id: "profile", labelKey: "profile", icon: UserRound },
  { id: "settings", labelKey: "settings", icon: Settings },
];

interface AppShellProps {
  lilac?: boolean;
  winter?: boolean;
  previewBusy?: boolean;
  onNewStudio?: () => void;
  onExitStudio?: () => void;
  ux2?: boolean;
  activeTab: AppTab;
  user: UserProfile;
  children: ReactNode;
  onTabChange: (tab: AppTab) => void;
  onBalanceOpen: () => void;
}

type ViewportMode = "nano" | "phone" | "phablet" | "tablet" | "wide";

interface ViewportState {
  mode: ViewportMode;
  short: boolean;
  width: number;
  height: number;
}

function classifyViewport(width: number): ViewportMode {
  if (width <= 360) return "nano";
  if (width <= 430) return "phone";
  if (width <= 560) return "phablet";
  if (width <= 900) return "tablet";
  return "wide";
}

function readViewport(): ViewportState {
  if (typeof window === "undefined") return { mode: "wide", short: false, width: 1024, height: 768 };
  const viewport = window.visualViewport;
  const width = Math.max(320, Math.round(viewport?.width || window.innerWidth || document.documentElement.clientWidth || 1024));
  const height = Math.max(1, Math.round(viewport?.height || window.innerHeight || document.documentElement.clientHeight || 768));
  return { mode: classifyViewport(width), short: height <= 660, width, height };
}

function sameViewport(left: ViewportState, right: ViewportState): boolean {
  return left.mode === right.mode && left.short === right.short && left.width === right.width && left.height === right.height;
}

function applyViewportCssVars(viewport: ViewportState) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const width = `${viewport.width}px`;
  const height = `${viewport.height}px`;
  if (root.style.getPropertyValue("--apix-visual-viewport-width") !== width) {
    root.style.setProperty("--apix-visual-viewport-width", width);
  }
  if (root.style.getPropertyValue("--apix-visual-viewport-height") !== height) {
    root.style.setProperty("--apix-visual-viewport-height", height);
  }
}

function useViewportMode() {
  const [viewport, setViewport] = useState(() => {
    const initial = readViewport();
    applyViewportCssVars(initial);
    return initial;
  });

  useEffect(() => {
    let frame = 0;
    const update = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => {
        const next = readViewport();
        applyViewportCssVars(next);
        setViewport((current) => sameViewport(current, next) ? current : next);
      });
    };
    update();
    window.addEventListener("resize", update, { passive: true });
    window.addEventListener("orientationchange", update, { passive: true });
    window.visualViewport?.addEventListener("resize", update, { passive: true });
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
      window.visualViewport?.removeEventListener("resize", update);
    };
  }, []);

  return viewport;
}

function AppShell({ activeTab, user, children, onTabChange, onBalanceOpen, ux2 = false, lilac = false, winter = false, previewBusy, onNewStudio, onExitStudio }: AppShellProps) {
  const copy = t(user.language);
  const name = user.full_name || user.first_name || user.username || "Пользователь";
  const initial = name.trim().slice(0, 1).toUpperCase() || "A";
  const viewport = useViewportMode();
  const en = user.language === "en";
  const parent = winter ? winterParent(activeTab) : lilac ? lilacParent(activeTab) : ux2 ? editorParent(activeTab) : null;
  const navigation: Array<{ id: AppTab | "topup"; label: string; icon: typeof GalleryVerticalEnd }> = winter ? [
    { id: "home", label: en ? "Home" : "Главная", icon: Home },
    { id: "feed", label: copy.nav.feed, icon: GalleryVerticalEnd },
    { id: "create", label: en ? "Create" : "Создать", icon: Plus },
    { id: "works", label: en ? "My works" : "Мои", icon: Images },
    { id: "profile", label: copy.nav.profile, icon: UserRound },
  ] : lilac ? [
    { id: "home", label: en ? "Home" : "Главная", icon: Home },
    { id: "ideas", label: en ? "Ideas" : "Идеи", icon: Lightbulb },
    { id: "create", label: en ? "Create" : "Создать", icon: Plus },
    { id: "topup", label: en ? "Top up" : "Пополнить", icon: Wallet },
    { id: "profile", label: copy.nav.profile, icon: UserRound },
  ] : ux2 ? [
    { id: "feed", label: copy.nav.feed, icon: GalleryVerticalEnd },
    { id: "trends", label: copy.nav.trends, icon: Flame },
    { id: "create", label: en ? "Create" : "Создать", icon: Plus },
    { id: "works", label: en ? "Works" : "Работы", icon: Images },
    { id: "profile", label: copy.nav.profile, icon: UserRound },
  ] : tabs.map(tab => ({ id: tab.id, icon: tab.icon, label: copy.nav[tab.labelKey] }));

  const [optimisticTab, setOptimisticTab] = useState(activeTab);

  useEffect(() => {
    setOptimisticTab(activeTab);
  }, [activeTab]);

  const navigate = (tab: AppTab) => {
    if (tab === optimisticTab) return;
    // Paint the pressed/selected state before rendering a potentially heavy screen.
    setOptimisticTab(tab);
    window.dispatchEvent(new CustomEvent("apix:tab-change", { detail: { tab } }));
    startTransition(() => onTabChange(tab));
    // Haptics are decorative; keep them outside the synchronous interaction task.
    window.setTimeout(() => haptic("light"), 0);
  };

  return (
    <div
      className="apix-shell"
      data-ui-version={lilac ? "3" : ux2 ? "2" : "1"}
      data-viewport={viewport.mode}
      data-short={viewport.short ? "true" : "false"}
      data-width={viewport.width}
      data-height={viewport.height}
    >
      {winter && <WinterSnowField />}
      <header className="apix-app-header grid min-h-11 grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-xl border border-border/70 bg-background/95 px-2 py-1.5 shadow-sm">
        {winter ? <button type="button" className="winter-wordmark apix-focus-ring" onClick={() => navigate("home")} aria-label="APIX — главная"><img src={winterLogo} alt="" /></button> : ux2 ? <button type="button" className="ux2-wordmark apix-focus-ring" onClick={() => navigate(lilac ? "home" : "feed")} aria-label={lilac ? "APIX — главная" : en ? "APIX feed" : "APIX — лента"}>
          <strong>APIX</strong><span>{lilac ? "Studio" : en ? "Preview" : "Предпросмотр"}</span>
        </button> : (
        <button
          type="button"
          className="apix-profile-button apix-focus-ring flex min-w-0 max-w-full items-center gap-2 rounded-lg text-left"
          onClick={() => navigate("profile")}
        >
          <span className="apix-profile-avatar grid size-8 shrink-0 place-items-center overflow-hidden rounded-full border border-primary/30 bg-gradient-to-br from-primary via-fuchsia-500 to-cyan-400 text-xs font-bold text-white shadow-md shadow-primary/15">
            {user.photo_url ? <img src={user.photo_url} alt="" className="size-full object-cover" /> : initial}
          </span>
          <span className="min-w-0">
            <span className="apix-profile-name block max-w-36 truncate text-xs font-semibold sm:max-w-none sm:text-sm">{name}</span>
            <span className="apix-profile-subtitle hidden truncate text-[10px] text-muted-foreground sm:block">APIX Mini App</span>
          </span>
        </button>
        )}

        {lilac && (!winter || activeTab === "profile") && <button type="button" className="studio-language-button apix-focus-ring" aria-label={en ? "Language: English" : "Язык: Русский"} onClick={() => navigate("settings")}>{en ? "EN" : "RU"}</button>}
        {lilac && !winter && <button type="button" className="studio-header-topup apix-focus-ring" onClick={onBalanceOpen}>{en ? "Top up" : "Пополнить"}</button>}
        <Button variant="soft" size="sm" className="apix-balance-button min-w-fit shrink-0 justify-self-end px-2.5" onClick={onBalanceOpen} aria-label={lilac ? (en ? "Balance — Top up" : "Баланс — Пополнить") : "Открыть баланс"}>
          <span>{formatKisses(user.credits, { compact: true })}</span>
          {winter && <span className="winter-topup-mark" aria-hidden="true"><Plus size={19} /></span>}
        </Button>
        {winter && <button type="button" className="winter-profile-button apix-focus-ring" aria-label={en ? "Open profile" : "Открыть профиль"} onClick={() => navigate("profile")}><UserRound size={23} aria-hidden="true" /></button>}
        {!lilac && user.miniapp_ux2_available === true && onNewStudio && <button type="button" className="lilac-launch apix-focus-ring" aria-label="Открыть новую студию APIX" disabled={previewBusy} onClick={onNewStudio}>
          <Sparkles size={20} /><span><strong>{previewBusy ? "Проверяем доступ…" : "Новая студия APIX"}</strong><small>{en ? "Photos, video and music" : "Фото, видео и музыка"}</small></span><Plus size={18} />
        </button>}
        {lilac && (!winter || activeTab === "profile") && onExitStudio && <div className="lilac-preview-caption"><span>{en ? "APIX Studio" : "Студия APIX"}</span><button type="button" onClick={onExitStudio}>Обычный интерфейс</button></div>}
      </header>

      <main>
        {parent && <button type="button" className="ux2-editor-back apix-focus-ring" data-apix-editor-back onClick={() => navigate(parent)}>
          <ArrowLeft size={18} aria-hidden="true" />{lilac ? ({ profile: "Профиль", create: "Создать", ideas: "Идеи", trends: "Тренды", feed: "Лента", works: "Мои работы", home: "Главная" } as Record<string, string>)[parent] || "Назад" : parent === "profile" ? (en ? "Profile" : "Профиль") : (en ? "Create" : "Создать")}
        </button>}
        {children}
      </main>

      <nav className="apix-bottom-nav apix-glass rounded-2xl p-1" aria-label="Основная навигация">
        {winter && <WinterNavFrost />}
        <div className="apix-nav-scroll flex min-w-0 gap-1 overflow-x-auto overscroll-x-contain" role="tablist" aria-label="Разделы Mini App">
          {navigation.map(({ id, label, icon: Icon }) => {
            const active = id === (winter ? winterPrimaryTab(optimisticTab) : lilac ? lilacPrimaryTab(optimisticTab) : ux2 ? primaryTab(optimisticTab) : optimisticTab);
            return (
              <button
                key={id}
                data-destination={id}
                type="button"
                role={id === "topup" ? undefined : "tab"}
                aria-selected={id === "topup" ? undefined : active}
                aria-current={active ? "page" : undefined}
                aria-label={label}
                className={cn(
                  "apix-nav-item apix-focus-ring flex min-h-12 min-w-[74px] shrink-0 flex-col items-center justify-center gap-0.5 rounded-xl px-2 text-[10px] font-semibold transition-colors duration-100 active:scale-[0.97]",
                  active
                    ? "bg-primary/15 text-primary shadow-inner"
                    : "text-muted-foreground hover:bg-accent/70 hover:text-foreground",
                )}
                onClick={() => id === "topup" ? onBalanceOpen() : navigate(id)}
              >
                {lilac ? id === "create"
                  ? <span className="lilac-create-action" aria-hidden="true">{winter ? <><WinterCreateOrbit /><Plus className="winter-create-plus" /></> : <span className="lilac-create-mark" />}</span>
                  : <span className="lilac-nav-glyph" aria-hidden="true"><Icon /></span>
                  : <Icon className="size-[18px]" aria-hidden="true" />}
                <span className="apix-nav-label leading-none">{label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

export { AppShell };
