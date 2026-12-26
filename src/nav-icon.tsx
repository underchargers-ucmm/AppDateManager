const paths = {
  ADM: 'M9 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4 M13 4h8v8 M21 4l-9 9 M7 10l3 3-3 3',
  Dashboard: 'M3 11V5a2 2 0 0 1 2-2h4v8z M13 3h6a2 2 0 0 1 2 2v4h-8z M3 15h6v6H5a2 2 0 0 1-2-2z M13 13h8v6a2 2 0 0 1-2 2h-6z',
  Projects: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18',
  'Development Files': 'M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10z M13 3v5a2 2 0 0 0 2 2h5 M10 13l-2 2 2 2 M14 13l2 2-2 2',
  Terminal: 'M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z M7 9l3 3-3 3 M13 15h4',
  'Build Queue': 'M6 4h13a2 2 0 0 1 2 2v3H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M4 12h17v3H6a2 2 0 0 1-2-2z M4 18h17v1a1 1 0 0 1-1 1H6a2 2 0 0 1-2-2z M8 6.5h.01',
  'Live Logs': 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M7 8h10 M7 12h6 M7 16h10',
  'Build History': 'M3 11a9 9 0 1 1 2.6 7.3 M3 5v6h6 M12 7v5l3 2',
  Artifacts: 'M12 3l8 4.5a2 2 0 0 1 1 1.7v5.6a2 2 0 0 1-1 1.7L12 21l-8-4.5a2 2 0 0 1-1-1.7V9.2a2 2 0 0 1 1-1.7z M3.5 8.5 12 13l8.5-4.5 M12 13v8 M8 5.3l8.5 4.8',
  'OTA Updates': 'M6 18h-1a4 4 0 0 1-.4-8A7 7 0 0 1 18 9h.5a4.5 4.5 0 1 1 0 9H18 M12 21v-9 M8.5 15.5 12 12l3.5 3.5',
  'Key Manager': 'M15.5 3a5.5 5.5 0 0 1 0 11c-.7 0-1.4-.1-2-.4L7 20H3v-4l6.4-6.5a5.5 5.5 0 0 1 6.1-6.5z M16 8h.01 M7 12l3 3',
  Autopilot: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M10 8.5v7l5.5-3.5z',
  'AI Workspace': 'M4 4h16v13H4z M8 21h8 M12 17v4 M7 8h10 M7 12h6',
  Browser: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M2 12h20 M12 2c3 3 4 6.5 4 10s-1 7-4 10c-3-3-4-6.5-4-10s1-7 4-10z',
  'Web Lab': 'M4 4h16v13H4z M8 21h8 M12 17v4 M8 8l-2 3 2 3 M16 8l2 3-2 3 M13 7l-2 8',
  'Device Lab': 'M4 4h8a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M7 17h2 M17 7h3a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-3 M17 16.5h2',
  Environment: 'M8 3h8v4l4.4 9.8A3 3 0 0 1 17.7 21H6.3a3 3 0 0 1-2.7-4.2L8 7z M6 13h12 M10 17h.01 M14 16h.01',
  Settings: 'M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8z M10 3h4l.6 2.3 1.6.9 2.3-.6 2 3.4-1.7 1.7v2.6l1.7 1.7-2 3.4-2.3-.6-1.6.9L14 21h-4l-.6-2.3-1.6-.9-2.3.6-2-3.4 1.7-1.7v-2.6L3.5 9l2-3.4 2.3.6 1.6-.9z',
  Info: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 11v5 M12 7.5h.01',
  Close: 'M6 6l12 12 M18 6 6 18',
  Plus: 'M12 5v14 M5 12h14',
  Arrow: 'M4 12h15 M13 6l6 6-6 6',
  Activity: 'M3 12h4l3-7 4 14 3-7h4',
  Branch: 'M6 8v8 M18 8v2a4 4 0 0 1-4 4H6 M6 3a2.5 2.5 0 1 0 .01 5A2.5 2.5 0 0 0 6 3z M18 3a2.5 2.5 0 1 0 .01 5A2.5 2.5 0 0 0 18 3z M6 16a2.5 2.5 0 1 0 .01 5A2.5 2.5 0 0 0 6 16z',
  Edit: 'M13 5l6 6 M4 20l4.5-1 11-11a2.1 2.1 0 0 0-3-3l-11 11z',
  Search: 'M10.5 17a6.5 6.5 0 1 1 .01-13 6.5 6.5 0 0 1-.01 13z M16 16l4 4',
  Shield: 'M12 3 4 6v5c0 4.5 3.3 7.5 8 10 4.7-2.5 8-5.5 8-10V6z M9 12l2 2 4-4',
  Monitor: 'M4 4h16a1 1 0 0 1 1 1v12H3V5a1 1 0 0 1 1-1z M8 21h8 M12 17v4',
  Phone: 'M8 3h8a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z M11 17h2',
  Users: 'M9 11a3.5 3.5 0 1 0-.01-7A3.5 3.5 0 0 0 9 11z M2 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1 M17 4a3.5 3.5 0 0 1 0 7 M22 20v-1a5 5 0 0 0-4-4.9',
  Cloud: 'M6 19h13a4 4 0 0 0 .4-8A7 7 0 0 0 6 9h-.5a5 5 0 0 0 .5 10z',
  History: 'M3 11a9 9 0 1 1 2.6 7.3 M3 5v6h6 M12 7v5l3 2',
  Refresh: 'M20 8a8 8 0 0 0-13-3L4 8 M4 4v4h4 M4 16a8 8 0 0 0 13 3l3-3 M20 20v-4h-4',
} as const;

export type IconName = keyof typeof paths;

export function NavIcon({label, size = 18}: {label: IconName; size?: number}) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" focusable="false" aria-hidden="true">
    <path d={paths[label]}/>
  </svg>;
}
