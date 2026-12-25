import { useState, type ChangeEvent } from "react";
import { Button } from "@/components/ui/button";

type Props = {
  audioIds: string[];
  limit: number;
  disabled?: boolean;
  onChange: (audioIds: string[]) => void;
  onUpload: (file: File) => Promise<string>;
  onBusyChange: (busy: boolean) => void;
};

export function SeedanceAudioInput({ audioIds, limit, disabled, onChange, onUpload, onBusyChange }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files || []);
    event.currentTarget.value = "";
    if (!files.length) return;
    setError("");
    if (audioIds.length + files.length > limit) {
      setError(`Можно добавить до ${limit} дорожек.`);
      return;
    }
    setBusy(true);
    onBusyChange(true);
    const next = [...audioIds];
    try {
      for (const file of files) {
        next.push(await onUpload(file));
        onChange([...next]);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось загрузить аудио.");
    } finally {
      setBusy(false);
      onBusyChange(false);
    }
  }

  return (
    <div className="apix-uploader-card grid gap-2 rounded-xl border border-border/75 bg-card/40 p-2" role="group" aria-label="Аудиореференсы Seedance 2.5">
      <p className="text-xs font-semibold">Аудиореференсы</p>
      <p className="text-xs text-muted-foreground">До {limit} файлов MP3 или WAV по 15 МБ. От 2 до 30 сек на файл, до 30 сек суммарно.</p>
      <label className="grid gap-1 text-xs">
        {busy ? "Загрузка аудио…" : "Добавить аудио"}
        <input aria-label="Добавить аудио" type="file" accept=".mp3,.wav,audio/mpeg,audio/wav" multiple
          disabled={disabled || busy || audioIds.length >= limit} onChange={event => void addFiles(event)} />
      </label>
      {audioIds.map((id, index) => (
        <div className="flex items-center justify-between text-xs" key={id}>
          <span>Аудио {index + 1}</span>
          <Button type="button" size="sm" variant="outline" aria-label={`Убрать аудио ${index + 1}`}
            disabled={disabled || busy} onClick={() => onChange(audioIds.filter(value => value !== id))}>
            Убрать
          </Button>
        </div>
      ))}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </div>
  );
}
