const NAV_ITEMS = [
  { id: 'map', label: 'Map' },
  { id: 'alerts', label: 'My alerts' },
  { id: 'city', label: 'For city halls', adminOnly: true },
  { id: 'about', label: 'About the data' },
];

export default function TopBar({ activeView, onChangeView, userEmail, isAdmin }) {
  const items = [
    ...NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin),
    { id: 'login', label: userEmail ? 'Account' : 'Sign in' },
  ];

  return (
    <>
      <div className="top">
        <div className="brand">
          <span className="logo" aria-hidden="true"><i /><i /><i /><i /></span>
          Skyhaler
        </div>
        <div className="city"><span className="city-dot" />Bucharest</div>
      </div>

      <nav className="topnav" aria-label="Primary navigation">
        {items.map((item) => (
          <button
            key={item.id}
            className={activeView === item.id ? 'active' : ''}
            onClick={() => onChangeView(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      <button
        className={`reportcta ${activeView === 'report' ? 'active' : ''}`}
        onClick={() => onChangeView('report')}
      >
        Report a plot
      </button>
    </>
  );
}