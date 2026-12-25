import type { AppTab } from "@/lib/types";
export function winterPrimaryTab(tab: AppTab): AppTab {
  if (["home", "feed", "create", "works", "profile"].includes(tab)) return tab;
  if (["ideas", "trends", "studio"].includes(tab)) return "feed";
  if (tab === "library") return "works";
  if (["settings", "help", "billing", "owner", "account"].includes(tab)) return "profile";
  return "create";
}
export function winterParent(tab: AppTab): AppTab | null {
  const primary = winterPrimaryTab(tab);
  return primary === tab ? null : primary;
}
