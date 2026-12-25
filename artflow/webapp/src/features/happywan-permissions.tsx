import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";

type Requester = <T>(path: string, init?: RequestInit) => Promise<T>;
type State = { revision: number; owner_id: number; active: boolean;
  recipe: { slots: { id: string; kind: string; title: string; replaceable: boolean }[] } };

export function HappyWanPermissions({ id, request }: { id: number; request: Requester }) {
  const [state, setState] = useState<State | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const path = `/trends/feed/${id}/permissions`;
  useEffect(() => {
    const controller = new AbortController();
    request<State>(path, { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setState(value);
    }).catch(error => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => controller.abort();
  }, [path, request]);

  async function save(form: HTMLFormElement | null) {
    if (!state || busy) return;
    const data = new FormData();
    data.set("owner_id", String(state.owner_id));
    data.set("revision", String(state.revision));
    data.set("consent", form ? "grant" : "revoke");
    if (form) new FormData(form).forEach((value, key) => {
      if (value instanceof File && value.size) data.set(key, value);
    });
    setBusy(true);
    try {
      const updated = await request<Pick<State, "revision" | "active">>(path, { method: "POST", body: data });
      setState({ ...state, ...updated });
      setMessage(updated.active ? "Повтор разрешён." : "Разрешение отозвано.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Обновите страницу и проверьте разрешение.");
    } finally { setBusy(false); }
  }

  return <section className="grid gap-2 rounded-lg border p-3 text-sm" aria-label="Повторы в ленте">
    <strong>Повторы в ленте · {state ? state.active ? "разрешены" : "выключены" : "проверка"}</strong>
    {state && <form key={state.revision} className="grid gap-2" onSubmit={event => {
      event.preventDefault(); void save(event.currentTarget);
    }}>
      {state.active && <p>Сейчас закреплены материалы · {state.recipe.slots.filter(slot => slot.replaceable === false)
        .map(slot => slot.title).join(", ") || "нет"}. Новые условия заменят прежние.</p>}
      <p>Публикация включает повтор оригинальной работы со своими материалами. Промпт и исходные файлы остаются закрытыми. Закрепить файл для повторов можно здесь, загрузив его заново.</p>
      {state.recipe.slots.map(slot => <label key={slot.id}>{slot.title}
        <input className="block w-full" disabled={busy} type="file" name={slot.id} accept={slot.kind + "/*"} />
      </label>)}
      <label><input required disabled={busy} type="checkbox" /> Подтверждаю права на новые файлы, которые закрепляю для повторов.</label>
      <Button disabled={busy} type="submit">{state.active ? "Сохранить материалы" : "Включить повтор снова"}</Button>
      {state.active && <Button disabled={busy} type="button" variant="outline" onClick={() => void save(null)}>Отозвать разрешение</Button>}
    </form>}
    {message && <p role="status">{message}</p>}
  </section>;
}
