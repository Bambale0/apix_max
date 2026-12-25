import { useEffect, useState } from "react";
import { Share2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { MiniAppApi } from "@/lib/api";
import { channelShareLink, openExternalUrl } from "@/lib/telegram";

export function ChannelShareButton({ generationId, className }: { generationId: number; className?: string }) {
  const [username, setUsername] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    new MiniAppApi("").getAuthConfig().then((config) => {
      if (!active) return;
      setUsername(config.bot_username || "");
      setFailed(!channelShareLink(config.bot_username || "", generationId));
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [generationId, attempt]);
  const link = channelShareLink(username, generationId);
  return <Button type="button" variant="outline" className={className} disabled={!link && !failed}
    onClick={() => {
      if (link) {
        try { openExternalUrl(link); } catch { toast.error("Не удалось открыть Telegram."); }
      } else {
        setFailed(false);
        setAttempt((value) => value + 1);
      }
    }}>
    <Share2 aria-hidden="true" /> {failed ? "Повторить подключение к Telegram" : "Поделиться с кнопкой"}
  </Button>;
}
