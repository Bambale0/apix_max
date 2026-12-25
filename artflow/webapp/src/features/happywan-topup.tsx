import { Button } from "@/components/ui/button";
import { openStudioTopup } from "@/lib/studio-balance";

export function HappyWanTopup({ viewerId, miniApp = false, disabled = false }: {
  viewerId: number; miniApp?: boolean; disabled?: boolean;
}) {
  if (miniApp) return <Button type="button" size="sm" disabled={disabled}
    onClick={() => openStudioTopup(viewerId)}>Пополнить баланс</Button>;
  return <a className="text-sm font-medium text-primary underline" href="/account.html#billing"
    target="_blank" rel="noopener noreferrer">Пополнить баланс</a>;
}
