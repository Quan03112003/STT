import type { SVGProps } from "react";

export type IconName = "home" | "chat" | "upload" | "calendar" | "users" | "files" | "activity" | "search" | "bell" | "sparkles" | "arrow" | "play" | "more" | "trash" | "retry" | "stop" | "check" | "clock" | "storage" | "audio" | "video" | "logout" | "google" | "plus" | "mic" | "send" | "copy"
  | "close"
  | "phone"
  | "mail"
  | "globe"
  | "reply"
  | "edit"
  | "download"
  | "user-plus"
  | "arrow-left"
  | "arrow-right"
  | "settings"
  | "folder"
  | "image"
  | "link"
  | "mic-off"
  | "video-off"
  | "monitor"
  | "monitor-off"
  | "phone-off"
  | "user"
  | "loader"
  | "volume"
  | "wifi"
  | "chevron-down";

const paths: Record<IconName, React.ReactNode> = {
  home: <><path d="m3 10 9-7 9 7"/><path d="M5 9v11h14V9"/><path d="M9 20v-6h6v6"/></>,
  chat: <><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/><path d="M8 9h8M8 13h5"/></>,
  upload: <><path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M5 20h14"/></>,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></>,
  users: <><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></>,
  files: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h6"/></>,
  activity: <><path d="M3 12h4l3-8 4 16 3-8h4"/></>,
  search: <><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></>,
  bell: <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/></>,
  sparkles: <><path d="m12 3-1.2 3.8L7 8l3.8 1.2L12 13l1.2-3.8L17 8l-3.8-1.2Z"/><path d="m5 14-.8 2.2L2 17l2.2.8L5 20l.8-2.2L8 17l-2.2-.8Z"/><path d="m19 14-.6 1.4L17 16l1.4.6L19 18l.6-1.4L21 16l-1.4-.6Z"/></>,
  arrow: <><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></>,
  play: <><circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4Z"/></>,
  more: <><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></>,
  trash: <><path d="M3 6h18M8 6V4h8v2M19 6l-1 15H6L5 6M10 11v6M14 11v6"/></>,
  retry: <><path d="M20 6v5h-5"/><path d="M19 11a8 8 0 1 0 1 5"/></>,
  stop: <rect x="6" y="6" width="12" height="12" rx="2"/>,
  check: <path d="m5 12 4 4L19 6"/>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  storage: <><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/></>,
  audio: <><path d="M9 18V5l10-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/></>,
  video: <><rect x="3" y="5" width="14" height="14" rx="2"/><path d="m17 10 4-3v10l-4-3"/></>,
  logout: <><path d="M10 17l5-5-5-5M15 12H3"/><path d="M21 19V5a2 2 0 0 0-2-2h-6"/></>,
  google: <><path d="M21 12.2c0-.7-.1-1.4-.2-2H12v3.8h5a4.3 4.3 0 0 1-1.9 2.8v2.4h3.1c1.8-1.7 2.8-4.1 2.8-7Z"/><path d="M12 21c2.5 0 4.6-.8 6.2-2.2l-3.1-2.4c-.8.6-1.9.9-3.1.9-2.4 0-4.5-1.7-5.2-3.9H3.6v2.5A9.4 9.4 0 0 0 12 21Z"/><path d="M6.8 13.4a5.6 5.6 0 0 1 0-2.8V8.1H3.6a9.4 9.4 0 0 0 0 7.8Z"/><path d="M12 6.7c1.4 0 2.6.5 3.5 1.4l2.7-2.7A9.1 9.1 0 0 0 3.6 8.1l3.2 2.5c.7-2.2 2.8-3.9 5.2-3.9Z"/></>,
  plus: <><path d="M12 5v14M5 12h14"/></>,
  mic: <><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/></>,
  send: <><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></>,
  "mic-off": (
  <>
    <path d="M2 2l20 20"/>
    <path d="M9 9v3a3 3 0 0 0 5.1 2.1"/>
    <path d="M15 5.5V5a3 3 0 0 0-5.2-2"/>
    <path d="M5 10a7 7 0 0 0 11 5.7M19 10v1M12 17v5M8 22h8"/>
  </>
),

"video-off": (
  <>
    <path d="M2 2l20 20"/>
    <path d="M10.5 5H17a2 2 0 0 1 2 2v6.5"/>
    <path d="M17 17H5a2 2 0 0 1-2-2V7a2 2 0 0 1 .5-1.3"/>
    <path d="m17 10 4-3v6"/>
  </>
),

monitor: (
  <>
    <rect x="2" y="3" width="20" height="14" rx="2"/>
    <path d="M8 21h8M12 17v4"/>
  </>
),

"monitor-off": (
  <>
    <path d="M2 2l20 20"/>
    <path d="M6.5 6.5H4a2 2 0 0 0-2 2V15a2 2 0 0 0 2 2h12.5"/>
    <path d="M22 12V8.5a2 2 0 0 0-2-2h-3"/>
    <path d="M8 21h8M12 17v4"/>
  </>
),

"phone-off": (
  <>
    <path d="M10.7 5.1a11 11 0 0 1 8.2 8.2"/>
    <path d="M22 16.9v3a2 2 0 0 1-2.2 2A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7l.4 2.6a2 2 0 0 1-.6 1.8l-1.7 1.7a16 16 0 0 0 3.4 4.1"/>
    <path d="M2 2l20 20"/>
  </>
),

user: (
  <>
    <circle cx="12" cy="8" r="4"/>
    <path d="M4 20a8 8 0 0 1 16 0"/>
  </>
),

loader: (
  <>
    <path d="M12 2v4M12 18v4M4.9 4.9l2.8 2.8M16.3 16.3l2.8 2.8M2 12h4M18 12h4M4.9 19.1l2.8-2.8M16.3 7.7l2.8-2.8"/>
  </>
),

volume: (
  <>
    <path d="M11 5 6 9H2v6h4l5 4V5Z"/>
    <path d="M15.5 8.5a5 5 0 0 1 0 7"/>
  </>
),

wifi: (
  <>
    <path d="M5 12.5a10 10 0 0 1 14 0"/>
    <path d="M8.5 16a5 5 0 0 1 7 0"/>
    <circle cx="12" cy="20" r="1" fill="currentColor" stroke="none"/>
  </>
),

"chevron-down": (
  <>
    <path d="m6 9 6 6 6-6"/>
  </>
),
  copy: (
  <>
    <rect x="9" y="9" width="11" height="11" rx="2"/>
    <rect x="4" y="4" width="11" height="11" rx="2"/>
  </>
),

close: (
  <>
    <path d="M6 6l12 12"/>
    <path d="M18 6L6 18"/>
  </>
),

phone: (
  <>
    <path d="M22 16.9v3a2 2 0 0 1-2.2 2A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7l.4 2.6a2 2 0 0 1-.6 1.8l-1.7 1.7a16 16 0 0 0 7.1 7.1l1.7-1.7a2 2 0 0 1 1.8-.6l2.6.4A2 2 0 0 1 22 16.9z"/>
  </>
),

mail: (
  <>
    <rect x="3" y="5" width="18" height="14" rx="2"/>
    <path d="m3 7 9 6 9-6"/>
  </>
),

globe: (
  <>
    <circle cx="12" cy="12" r="9"/>
    <path d="M3 12h18"/>
    <path d="M12 3a15 15 0 0 1 0 18"/>
    <path d="M12 3a15 15 0 0 0 0 18"/>
  </>
),

reply: (
  <>
    <path d="M9 17 4 12l5-5"/>
    <path d="M20 18c0-5-4-8-11-8H4"/>
  </>
),

edit: (
  <>
    <path d="M12 20h9"/>
    <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>
  </>
),

download: (
  <>
    <path d="M12 3v12"/>
    <path d="m7 10 5 5 5-5"/>
    <path d="M5 21h14"/>
  </>
),

"user-plus": (
  <>
    <circle cx="9" cy="8" r="4"/>
    <path d="M17 11v6"/>
    <path d="M14 14h6"/>
    <path d="M3 20a6 6 0 0 1 12 0"/>
  </>
),

"arrow-left": (
  <>
    <path d="M19 12H5"/>
    <path d="m11 18-6-6 6-6"/>
  </>
),

"arrow-right": (
  <>
    <path d="M5 12h14"/>
    <path d="m13 6 6 6-6 6"/>
  </>
),

settings: (
  <>
    <circle cx="12" cy="12" r="3"/>
    <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 0 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1A1.7 1.7 0 0 0 10 3.2V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5h.1a1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.2a1.7 1.7 0 0 0-1.4 1z"/>
  </>
),

folder: (
  <>
    <path d="M3 6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>
  </>
),

image: (
  <>
    <rect x="3" y="5" width="18" height="14" rx="2"/>
    <circle cx="8" cy="10" r="2"/>
    <path d="m21 17-5-5-6 6-3-3-4 4"/>
  </>
),

link: (
  <>
    <path d="M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1"/>
    <path d="M14 11a5 5 0 0 0-7 0l-2 2a5 5 0 1 0 7 7l1-1"/>
  </>
),

};

export function Icon({ name, size = 20, ...props }: { name: IconName; size?: number } & SVGProps<SVGSVGElement>) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>{paths[name]}</svg>;
}
