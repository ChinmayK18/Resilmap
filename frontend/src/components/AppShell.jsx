import { useEffect, useRef, useState } from 'react';
import { Activity, ChevronDown, CircleUserRound, CloudSun, FileText, Globe2, House, Info, LogOut, MapPinned, Sparkles } from 'lucide-react';

const links = [
  ['dashboard', 'Dashboard', House], ['map', 'Map & Simulation', MapPinned],
  ['ml', 'ML Insights', Sparkles], ['crisis', 'Crisis Planner', Activity], ['weather', 'Weather', CloudSun], ['reports', 'Reports', FileText], ['about', 'About Project', Info],
];

export function AppShell({ page, children, apiOnline, userEmail, onLogout }) {
  const [profileOpen, setProfileOpen] = useState(false);
  const profileRef = useRef(null);

  useEffect(() => {
    const closeOnOutsideClick = (event) => {
      if (!profileRef.current?.contains(event.target)) setProfileOpen(false);
    };
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') setProfileOpen(false);
    };
    document.addEventListener('pointerdown', closeOnOutsideClick);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsideClick);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, []);

  return <div className="platform-shell">
    <header className="platform-topbar">
      <a className="platform-brand" href="#dashboard" aria-label="ResilMap dashboard">
        <span className="brand-globe"><Globe2 size={25} strokeWidth={1.8}/></span>
        <span className="brand-copy"><b>ResilMap</b><small>Resilience intelligence</small></span>
      </a>
      <nav className="top-nav" aria-label="Main navigation">
        {links.map(([id, label, Icon]) => <a key={id} href={`#${id}`} className={`nav-link${page === id ? ' active' : ''}`} aria-current={page === id ? 'page' : undefined}>
          <span className="nav-icon"><Icon size={16} strokeWidth={1.8}/></span><b>{label}</b>
        </a>)}
      </nav>
      <div className="topbar-actions">
        <span className={`connection-pill${apiOnline ? '' : ' offline'}`} role="status"><i />{apiOnline ? 'API Connected' : 'API Unavailable'}</span>
        <div className="profile-menu" ref={profileRef}>
          <button type="button" className="profile-button" aria-label="Open profile menu" aria-haspopup="menu" aria-expanded={profileOpen} aria-controls="profile-menu" onClick={() => setProfileOpen((open) => !open)}>
            <CircleUserRound size={22}/><ChevronDown size={13}/>
          </button>
          {profileOpen && <div className="profile-popover" id="profile-menu" role="menu">
            <div className="profile-email"><small>Signed in as</small><b title={userEmail || 'Demo account'}>{userEmail || 'Demo account'}</b></div>
            <button type="button" className="profile-logout" role="menuitem" onClick={() => { setProfileOpen(false); onLogout?.(); }}><LogOut size={15}/>Log out</button>
          </div>}
        </div>
      </div>
    </header>
    <main className="platform-content">{children}</main>
  </div>;
}
