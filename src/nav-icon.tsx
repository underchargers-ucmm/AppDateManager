const paths: Record<string,string> = {
 Dashboard:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 Projects:'M3 7V5h7l2 2h9v13H3z',
 'Build Queue':'M4 6h16 M4 12h16 M4 18h16 M2 6h.01 M2 12h.01 M2 18h.01',
 'Live Logs':'M3 5h18v14H3z M7 9l3 3-3 3 M13 15h4',
 'Build History':'M3 12a9 9 0 1 1 3 7 M3 12V6 M3 12h6 M12 7v5l3 2',
 Artifacts:'M12 3l9 5v8l-9 5-9-5V8z M3 8l9 5 9-5 M12 13v8',
 'OTA Updates':'M12 20V4 M6 10l6-6 6 6 M4 20h16',
 'Key Manager':'M14 10a5 5 0 1 0-4 5l-6 6H2v-3l7-7',
 'Device Lab':'M4 3h10v18H4z M8 17h2 M17 7h4v14h-4',
 Environment:'M4 5h16v11H4z M8 21h8 M12 16v5',
 Settings:'M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6',
};
export function NavIcon({label}: {label: string}) {
 return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[label] ?? paths.Dashboard}/></svg>;
}
