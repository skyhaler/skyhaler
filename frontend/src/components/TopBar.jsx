const NAV_ITEMS = [
  { id: 'map', label: 'Map', requiresAuth: true },
  { id: 'alerts', label: 'My alerts', requiresAuth: true },
  { id: 'city', label: 'Reports', cityHallOnly: true },
];

export default function TopBar({ activeView, onChangeView, user }) {
  // App.jsx gives admin accounts the role 'city_hall' here; citizens never see the tab.
  const isCityHall = user?.role === 'city_hall';
  const visibleItems = NAV_ITEMS.filter(
    (item) => (!item.cityHallOnly || isCityHall) && (!item.requiresAuth || user)
  );

  return (
    <>
      <div className="top">
        <div className="brand">
          <span className="logo" aria-hidden="true"><i /><i /><i /><i /></span>
          Skyhaler
        </div>
      </div>

      {visibleItems.length > 0 && (
        <nav className="topnav" aria-label="Primary navigation">
          {visibleItems.map((item) => (
            <button
              key={item.id}
              className={activeView === item.id ? 'active' : ''}
              onClick={() => onChangeView(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>
      )}

      <div className="top-actions">
        <button
          className={`reportcta ${activeView === 'report' ? 'active' : ''}`}
          onClick={() => onChangeView('report')}
        >
          Report a plot
        </button>

        <button
          type="button"
          className={`user-btn ${activeView === 'account' ? 'active' : ''} ${user ? 'signed-in' : ''}`}
          aria-label="Account"
          title={user ? `Account (${user.email})` : 'Account'}
          onClick={() => onChangeView('account')}
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <circle cx="12" cy="8.2" r="4" />
            <path d="M4.5 20c1.4-3.7 4.2-5.5 7.5-5.5s6.1 1.8 7.5 5.5" />
          </svg>
        </button>
      </div>
    </>
  );
}