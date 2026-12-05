export default function ThemeFab({ isLightMode, onToggle }) {
  const label = isLightMode ? 'Switch to Dark Mode' : 'Switch to Light Mode';
  return (
    <button className="theme-fab" type="button" title={label} aria-label={label} onClick={onToggle}>
      <svg className="icon-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <circle cx="12" cy="12" r="4.5" fill="currentColor" fillOpacity="0.22" />
        <line x1="12" y1="2.2" x2="12" y2="4.4" />
        <line x1="12" y1="19.6" x2="12" y2="21.8" />
        <line x1="4.93" y1="4.93" x2="6.5" y2="6.5" />
        <line x1="17.5" y1="17.5" x2="19.07" y2="19.07" />
        <line x1="2.2" y1="12" x2="4.4" y2="12" />
        <line x1="19.6" y1="12" x2="21.8" y2="12" />
        <line x1="4.93" y1="19.07" x2="6.5" y2="17.5" />
        <line x1="17.5" y1="6.5" x2="19.07" y2="4.93" />
      </svg>
      <svg className="icon-moon" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M20.6 14.7A8.5 8.5 0 0 1 9.3 3.4a8.5 8.5 0 1 0 11.3 11.3z" />
      </svg>
    </button>
  );
}