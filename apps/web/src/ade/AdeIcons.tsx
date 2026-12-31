// Crisp inline SVG icons for /ade (zero system font dependency, zero tofu boxes).
export type AdeIconName =
  | 'rings' | 'bots' | 'comms' | 'tasks' | 'dream' | 'settings'
  | 'edit' | 'close' | 'folder' | 'phone' | 'clip' | 'file'
  | 'building' | 'check' | 'arrowRight' | 'arrowLeft' | 'arrowUp' | 'search'

export function AdeNavIcon({ name, size = 17 }: { name: AdeIconName; size?: number }) {
  const common = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.8,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true,
    style: { flexShrink: 0, display: 'inline-block', verticalAlign: 'middle' },
  }
  switch (name) {
    case 'rings':
      return <svg {...common}><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="5" /><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none" /></svg>
    case 'bots':
      return <svg {...common}><rect x="4" y="6" width="16" height="12" rx="3" /><path d="M12 3v3" /><circle cx="9.5" cy="12" r="1.2" fill="currentColor" stroke="none" /><circle cx="14.5" cy="12" r="1.2" fill="currentColor" stroke="none" /><path d="M9 15.2h6" /></svg>
    case 'comms':
      return <svg {...common}><path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7A2.5 2.5 0 0 1 17.5 16H10l-4.5 3.5V16H6.5A2.5 2.5 0 0 1 4 13.5v-7z" /></svg>
    case 'tasks':
      return <svg {...common}><rect x="4" y="4" width="16" height="16" rx="2.5" /><path d="M8 9h8M8 13h8M8 17h5" /></svg>
    case 'dream':
      return <svg {...common}><path d="M19.5 14.5A7.5 7.5 0 1 1 9.5 4.5a6 6 0 0 0 10 10z" /></svg>
    case 'settings':
      return <svg {...common}><circle cx="12" cy="12" r="3" /><path d="M12 3.5v2M12 18.5v2M4.5 12h2M17.5 12h2M6.2 6.2l1.4 1.4M16.4 16.4l1.4 1.4M17.8 6.2l-1.4 1.4M7.6 16.4l-1.4 1.4" /></svg>
    case 'edit':
      return <svg {...common}><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" /></svg>
    case 'close':
      return <svg {...common}><path d="M18 6 6 18M6 6l12 12" /></svg>
    case 'folder':
      return <svg {...common}><path d="M3 6.5A2.5 2.5 0 0 1 5.5 4H10l2 2h6.5A2.5 2.5 0 0 1 21 8.5v9a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5v-11z" /></svg>
    case 'phone':
      return <svg {...common}><rect x="6.5" y="2.5" width="11" height="19" rx="2" /><path d="M10.5 18h3" /></svg>
    case 'clip':
      return <svg {...common}><path d="m21.4 11.1-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5" /></svg>
    case 'file':
      return <svg {...common}><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6" /></svg>
    case 'building':
      return <svg {...common}><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M9 7h1M14 7h1M9 11h1M14 11h1M9 15h1M14 15h1M10 21v-3h4v3" /></svg>
    case 'check':
      return <svg {...common}><path d="M20 6 9 17l-5-5" /></svg>
    case 'arrowRight':
      return <svg {...common}><path d="M5 12h14M13 6l6 6-6 6" /></svg>
    case 'arrowLeft':
      return <svg {...common}><path d="M19 12H5M11 6l-6 6 6 6" /></svg>
    case 'arrowUp':
      return <svg {...common}><path d="M12 19V5M6 11l6-6 6 6" /></svg>
    case 'search':
      return <svg {...common}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
  }
}
