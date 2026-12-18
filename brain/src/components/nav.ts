import { Activity, CalendarClock, Network, Settings2, SquareTerminal } from "lucide-react";

export const NAV = [
  { href: "/", label: "Overview", keys: "G O", icon: SquareTerminal },
  { href: "/brain/model", label: "Model", keys: "G M", icon: Activity },
  { href: "/brain/memory", label: "Memory", keys: "G E", icon: Network },
  { href: "/brain/scheduled", label: "Scheduled", keys: "G T", icon: CalendarClock },
  { href: "/brain/settings", label: "Settings", keys: "G S", icon: Settings2 },
] as const;
