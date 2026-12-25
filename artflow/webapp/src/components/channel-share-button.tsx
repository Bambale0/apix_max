import { Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";

/** MAX channel publication requires its own permission and moderation flow. */
export function ChannelShareButton({ className }: { generationId: number; className?: string }) {
  return <Button type="button" variant="outline" className={className} disabled>
    <Share2 aria-hidden="true" /> Публикация в канал MAX пока недоступна
  </Button>;
}
