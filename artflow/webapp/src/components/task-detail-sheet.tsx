import { usePrivateMediaSource,savePrivateMedia } from "@/lib/private-media";
import { singleHappyWanPhoto } from "@/lib/happywan";
import { reopenCuratedHappyWan } from "@/lib/happywan-trend-nav";
import { Copy, ExternalLink, Library, RefreshCw, Share2, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { ChannelShareButton } from "@/components/channel-share-button";
import { RepeatCount } from "@/components/repeat-count";
import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import type { GenerationTask } from "@/lib/types";
import {
  firstMedia,
  formatCredits,
  formatRelativeDate,
  generationStatusLabel,
  isPendingTask,
  safeExternalUrl,
} from "@/lib/utils";
import { openExternalUrl } from "@/lib/max";

interface TaskDetailSheetProps {
  feedPermissions?: React.ReactNode;
  confirmPublicActions?: boolean;
  task: GenerationTask | null;
  open: boolean;
  busy?: boolean;
  onOpenChange: (open: boolean) => void;
  onRefresh: (task: GenerationTask) => void;
  onShare: (task: GenerationTask) => void;
  onToggleLibrary: (task: GenerationTask) => void;
  onReuse?: (task: GenerationTask) => void;
  onNativeReuse?: (task:GenerationTask,signal:AbortSignal)=>Promise<void>;
  onNativeAnimate?: (task:GenerationTask,index:number,signal:AbortSignal)=>Promise<void>;
  onAnimateHappyWan?: (task: GenerationTask, signal: AbortSignal) => Promise<void>;
  onAnimate?: (url: string) => void;
  onDownload?: (task: GenerationTask, signal: AbortSignal) => Promise<void>;
  onCopyLink?: (task: GenerationTask, signal: AbortSignal) => Promise<void>;
}

function statusVariant(task: GenerationTask): "success" | "warning" | "destructive" | "secondary" {
  if (task.status === "done" || task.status === "completed") return "success";
  if (task.status === "failed") return "destructive";
  if (isPendingTask(task)) return "warning";
  return "secondary";
}

function TaskDetailSheet({
  confirmPublicActions = false,
  task,
  open,
  busy,
  onOpenChange,
  onRefresh,
  feedPermissions,
  onShare,
  onToggleLibrary,
  onReuse,
  onNativeReuse,
  onNativeAnimate,
  onAnimate,
  onAnimateHappyWan,
  onDownload,
  onCopyLink,
}: TaskDetailSheetProps) {
  const [publicAction, setPublicAction] = useState<"feed" | "library" | null>(null);
  const [resultBusy, setResultBusy] = useState(false), [resultError, setResultError] = useState("");
  const resultAction = useRef<AbortController | null>(null);
  useEffect(() => setPublicAction(null), [task?.id, open]);
  useEffect(() => { setResultError(""); setResultBusy(false); return () => { resultAction.current?.abort(); resultAction.current = null; }; }, [task?.id, open]);
  const runResultAction = async (callback: (task: GenerationTask, signal: AbortSignal) => Promise<void>, label: string) => {
    if (!task || resultAction.current) return;
    const controller = new AbortController(); resultAction.current = controller; setResultBusy(true); setResultError("");
    try { await callback(task, controller.signal); if (!controller.signal.aborted) toast.success(label); }
    catch (e) { if (!controller.signal.aborted) setResultError(e instanceof Error ? e.message : "Не удалось выполнить действие. Повторите попытку."); }
    finally { if (resultAction.current === controller) { resultAction.current = null; setResultBusy(false); } }
  };
  const privatePreview=usePrivateMediaSource(task?.native_generation?firstMedia(task):"",open);
  if (!task) return null;
  // Thumbnails are suitable for the library, not for playback/open-original actions.
  const original = safeExternalUrl(task.result_url) || (task.result_urls || []).map(safeExternalUrl).find(Boolean) || "";
  const preview = safeExternalUrl(firstMedia(task));
  const media = original || preview;
  const isVideo = task.gen_type === "video" || /\.(mp4|webm|mov)(\?|$)/i.test(media);
  const isAudio = !isVideo && (["music", "audio"].includes(task.gen_type) || /\.(mp3|m4a|ogg|wav|aac|flac)(\?|$)/i.test(media));
  const promptVisible = Boolean(task.prompt && !task.prompt_hidden && task.prompt_actions_allowed !== false);
  const hasResult = Boolean(media) && !isPendingTask(task) && task.status !== "failed";
  const canPublish = hasResult && task.publication_allowed !== false;
  const playback=task.native_generation?privatePreview:media;
  const outputs = Array.from(new Set([task.result_url, ...(task.result_urls || [])].map(safeExternalUrl).filter(Boolean)));

  const copy = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(`${label} скопирован`);
    } catch {
      toast.error("Не удалось скопировать");
    }
  };

  return (
    <Sheet
      open={open}
      onOpenChange={onOpenChange}
      title={`Задача #${task.id}`}
      description={`${task.model} · ${formatRelativeDate(task.created_at)}`}
      footer={
        publicAction ? <div className="grid gap-2"><p role="status">{publicAction === "library" ? (task.native_generation ? "Промпт будет опубликован после проверки модератором." : "Задание станет доступно другим пользователям.") : task.model === "happywan" ? "Работа появится в ленте. Оригинальный сценарий можно будет повторить со своими материалами. Твои исходные файлы и текст промпта останутся закрытыми." : "Результат появится в общей ленте и будет виден другим пользователям."}</p><div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={() => setPublicAction(null)}>Отмена</Button><Button disabled={busy} onClick={() => { if (publicAction === "library") onToggleLibrary(task); else onShare(task); setPublicAction(null); }}>Подтвердить публикацию</Button></div></div> : <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
          {media && !task.native_generation ? (
            <Button className="w-full justify-center" size="sm" onClick={() => openExternalUrl(media)}>
              <ExternalLink /> Открыть
            </Button>
          ) : null}
          <Button
            className="w-full justify-center"
            size="sm"
            variant="outline"
            disabled={busy || !canPublish}
            onClick={() => (confirmPublicActions || task.model === "happywan") && !task.is_public_feed ? setPublicAction("feed") : onShare(task)}
          >
            <Share2 /> {task.is_public_feed ? "Убрать из ленты" : "Опубликовать"}
          </Button>
          <Button
            className="w-full justify-center"
            size="sm"
            variant="outline"
            disabled={busy || !promptVisible || (task.native_generation ? task.library_allowed!==true : task.publication_allowed===false)}
            onClick={() => confirmPublicActions && !task.is_prompt_library ? setPublicAction("library") : onToggleLibrary(task)}
          >
            {task.is_prompt_library ? <Trash2 /> : <Library />}
            {task.is_prompt_library ? "Убрать промпт" : confirmPublicActions ? "Опубликовать промпт" : "Сохранить промпт"}
          </Button>
        </div>
      }
    >
      <div className="grid gap-2.5">
        {(onDownload || onCopyLink) && <div className="grid gap-2"><div className="flex flex-wrap gap-2">{onDownload && hasResult && (!isVideo || Boolean(original)) && <Button variant="outline" disabled={busy || resultBusy} onClick={() => void runResultAction(onDownload, isVideo ? "Запрос на скачивание открыт" : "Файл подготовлен к скачиванию")}>{resultBusy ? "Подготавливаем…" : isVideo ? "Скачать видео" : "Скачать файл"}</Button>}{onCopyLink && !task.native_generation && task.is_public_feed && <Button variant="outline" disabled={busy || resultBusy} onClick={() => void runResultAction(onCopyLink, "Ссылка скопирована")}>Скопировать ссылку на работу</Button>}</div></div>}
        {!task.native_generation && task.is_public_feed && canPublish && !isAudio && ["image", "video"].includes(task.gen_type) && <ChannelShareButton generationId={task.id} className="min-h-12" />}
        {confirmPublicActions && outputs.length > 1 && <div className="lilac-output-list"><p>Результатов: {outputs.length}. Открывайте оригиналы отдельно.</p>{outputs.map((url, index) => <Button key={url} variant="outline" onClick={() => task.native_generation ? void savePrivateMedia(url,index+1).catch(()=>toast.error("Не удалось скачать файл")) : openExternalUrl(url)}>Оригинал {index + 1}</Button>)}</div>}
        {playback ? (
          <div className="overflow-hidden rounded-xl border border-border bg-muted">
            {isAudio ? (
              <audio src={playback} controls preload="metadata" className="w-full" aria-label="Аудиорезультат генерации" />
            ) : isVideo ? (
              <video src={playback} poster={!task.native_generation && preview && preview !== media ? preview : undefined} controls playsInline preload="metadata" className="max-h-[64dvh] w-full object-contain" />
            ) : (
              <img src={playback} alt="Результат генерации" className="max-h-[64dvh] w-full object-contain" />
            )}
          </div>
        ) : (
          <div className="grid min-h-32 place-items-center rounded-xl border border-dashed border-border bg-muted/40 text-center text-xs text-muted-foreground">
            {task.native_generation && task.status === "done" ? (task.result?.text || "Результат готов. Скачайте оригинал.") : task.status === "reconciliation_required" || task.recovery_required ? "Задача принята. Результат появится здесь автоматически." : task.status === "failed" ? "Результат не создан" : "Генерация ещё выполняется"}
          </div>
        )}

        {feedPermissions}
        <div className="flex flex-wrap items-center gap-1">
          <Badge variant={statusVariant(task)}>{generationStatusLabel(task.status)}</Badge>
          <Badge variant="outline">{task.gen_type}</Badge>
          {task.aspect_ratio ? <Badge variant="outline">{task.aspect_ratio}</Badge> : null}
          {task.duration ? <Badge variant="outline">{task.duration} сек</Badge> : null}
          <Badge variant="outline">{formatCredits(task.credits_spent)} кр.</Badge>
          {task.is_public_feed && <RepeatCount count={task.remixes} className="rounded-full border border-border px-2 py-1" />}
          {isPendingTask(task) ? (
            <Button variant="ghost" size="sm" className="ml-auto" disabled={busy} onClick={() => onRefresh(task)}>
              <RefreshCw className={busy ? "animate-spin" : ""} /> Обновить
            </Button>
          ) : null}
        </div>

        {task.error ? <div className="rounded-lg border border-destructive/20 bg-destructive/10 p-2.5 text-xs text-destructive">{task.error}</div> : null}
        {onNativeReuse && task.native_generation && task.status==="done" && promptVisible && ["image","video"].includes(task.gen_type) && <Button variant="outline" disabled={busy||resultBusy} onClick={()=>void runResultAction(onNativeReuse,"Рецепт восстановлен")}>Использовать задание в редакторе</Button>}
        {onReuse && !task.native_generation && promptVisible && ["image", "video"].includes(task.gen_type) && <Button variant="outline" disabled={busy} onClick={() => onReuse(task)}>Использовать задание в редакторе</Button>}
        {onNativeAnimate && task.native_generation && task.status==="done" && task.gen_type==="image" && outputs.map((url,index)=><Button key={`${url}:${index}`} variant="outline" disabled={busy||resultBusy} onClick={()=>void runResultAction((job,signal)=>onNativeAnimate(job,index,signal),"Фото добавлено в видеоредактор")}>{outputs.length===1?"Создать видео из результата":`Создать видео из фото ${index+1}`}</Button>)}
        {onAnimate && !task.native_generation && original && task.gen_type === "image" && !isPendingTask(task) && <Button variant="outline" disabled={busy} onClick={() => onAnimate(original)}>Создать видео из результата</Button>}
        {onAnimateHappyWan && singleHappyWanPhoto(task) && <Button variant="outline" disabled={busy || resultBusy} onClick={() => void runResultAction(onAnimateHappyWan, "Фото добавлено в HappyWan")}>Оживить фото в HappyWan</Button>}
        {resultError && <p role="alert" className="text-sm text-destructive">{resultError}</p>}

        <details className="apix-help rounded-lg border border-border px-2.5">
          <summary>Технические данные</summary>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 pb-2 text-xs">
            <dt className="text-muted-foreground">Task ID</dt>
            <dd className="flex min-w-0 items-center justify-end gap-1.5 text-right font-mono text-[10px]">
              <span className="truncate">{task.task_id || task.id}</span>
              <button type="button" aria-label="Скопировать Task ID" onClick={() => copy(String(task.task_id || task.id), "Task ID")}><Copy className="size-3.5" /></button>
            </dd>
            <dt className="text-muted-foreground">Модель</dt><dd className="truncate text-right">{task.model}</dd>
            <dt className="text-muted-foreground">Стоимость</dt><dd className="text-right">{formatCredits(task.credits_spent)} кредитов</dd>
          </dl>
        </details>

        {task.model === "happywan" && task.source_feed_gen_id ? <Button type="button" variant="outline" onClick={() => {
          onOpenChange(false);
          reopenCuratedHappyWan(-task.source_feed_gen_id!, task.id);
        }}>Повторить из ленты</Button> : null}
        {task.curated_trend_id ? <Button type="button" variant="outline" onClick={() => {
          onOpenChange(false);
          reopenCuratedHappyWan(task.curated_trend_id!, task.id);
        }}>Открыть рецепт тренда</Button> : null}
        {promptVisible ? (
          <details className="apix-help rounded-lg border border-border px-2.5">
            <summary>Промпт</summary>
            <div className="pb-2">
              <div className="mb-1 flex justify-end"><Button variant="ghost" size="sm" onClick={() => copy(task.prompt || "", "Промпт")}><Copy /> Копировать</Button></div>
              <p className="whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">{task.prompt}</p>
            </div>
          </details>
        ) : task.prompt_hidden ? (
          <details className="apix-help rounded-lg border border-border px-2.5">
            <summary>Почему промпт скрыт</summary>
            <p className="pb-2">Автор скрыл промпт. Повтор выполняется на backend без раскрытия текста.</p>
          </details>
        ) : null}
      </div>
    </Sheet>
  );
}

export { TaskDetailSheet };
