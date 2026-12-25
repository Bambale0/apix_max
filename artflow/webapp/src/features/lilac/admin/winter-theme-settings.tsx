import { Button } from "@/components/ui/button";
import { AdminFeedback, Confirmation } from "./primitives";
import { useSetting } from "./use-setting";

type WinterTheme = { enabled: boolean; revision: number };

export function WinterThemeSettings() {
  const setting = useSetting<WinterTheme, { enabled: boolean }>("/admin/winter-theme", row => ({ enabled: row.enabled }), row => row.revision);
  return <article className="lilac-panel grid gap-3">
    <h3>Новогодняя тема</h3>
    <p>Опенинг, леопардша, праздничные карточки, снег и оформление Studio. Изменение действует при следующем запуске приложения; обычные настройки и данные пользователей сохраняются.</p>
    <AdminFeedback busy={setting.busy} error={setting.error} />
    {setting.data && <>
      <p role="status">Тема: {setting.data.enabled ? "включена" : "выключена"}</p>
      <Button role="switch" aria-label="Новогодняя тема" aria-checked={setting.data.enabled} disabled={setting.busy || setting.locked}
        variant={setting.data.enabled ? "default" : "outline"} onClick={() => setting.prepare({ enabled: !setting.data!.enabled })}>
        {setting.data.enabled ? "Выключить" : "Включить"} новогоднюю тему
      </Button>
    </>}
    <Button variant="outline" disabled={setting.busy} onClick={() => void setting.load()}>Обновить состояние темы</Button>
    {setting.notice && <p role="status">{setting.notice}</p>}
    <Confirmation open={Boolean(setting.change)} busy={setting.busy} onCancel={setting.cancel} onConfirm={setting.execute}>
      <p>{setting.change?.next.enabled ? "Включить праздничное оформление и опенинг для всех пользователей Studio?" : "Отключить праздничное оформление и опенинг? При следующем открытии будет обычный интерфейс."}</p>
    </Confirmation>
  </article>;
}
