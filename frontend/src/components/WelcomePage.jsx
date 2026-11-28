import { Activity, ArrowDown, ArrowRight, CloudSun, Globe2, MapPinned, ShieldCheck, Sparkles, Waves } from 'lucide-react';

function EarthNetworkIllustration() {
  return <div className="welcome-visual" role="img" aria-label="Illustration of a connected Earth with infrastructure and hazard indicators">
    <div className="welcome-visual-glow" />
    <div className="welcome-orbit welcome-orbit-one" />
    <div className="welcome-orbit welcome-orbit-two" />
    <div className="welcome-earth">
      <svg viewBox="0 0 440 440" aria-hidden="true">
        <defs>
          <radialGradient id="earth-fill" cx="35%" cy="28%" r="78%"><stop offset="0" stopColor="#f7f4ff"/><stop offset=".62" stopColor="#d8e9f7"/><stop offset="1" stopColor="#c5d5ed"/></radialGradient>
          <linearGradient id="network-line" x1="0" x2="1" y1="0" y2="1"><stop stopColor="#967cda"/><stop offset="1" stopColor="#76b8ca"/></linearGradient>
          <clipPath id="earth-clip"><circle cx="220" cy="220" r="162"/></clipPath>
        </defs>
        <circle cx="220" cy="220" r="166" fill="url(#earth-fill)" stroke="#fff" strokeWidth="7"/>
        <g clipPath="url(#earth-clip)" fill="none" stroke="#fff" strokeOpacity=".6" strokeWidth="1.2">
          <ellipse cx="220" cy="220" rx="75" ry="162"/><ellipse cx="220" cy="220" rx="132" ry="162"/>
          <ellipse cx="220" cy="220" rx="162" ry="58"/><ellipse cx="220" cy="220" rx="162" ry="112"/>
        </g>
        <g clipPath="url(#earth-clip)" fill="#b8d9d1" opacity=".92">
          <path d="M98 115l25-27 36-8 21 13-9 20 17 13-7 23-24 7-12 22-24-3-6-20-25-10-9-17z"/>
          <path d="M166 190l26 8 20 24-6 27-13 22-4 33-17 29-14-14 2-31-11-24 5-24-11-25z"/>
          <path d="M229 104l35-15 31 13 9 18 28 8 15 23-18 16-31-5-16 17-30-4-10 20-24-13-18 4-8-24 18-15-8-22z"/>
          <path d="M285 218l32-8 33 17 9 26-16 20-27 4-20-20-20-7z"/>
        </g>
        <g clipPath="url(#earth-clip)" fill="none" stroke="url(#network-line)" strokeWidth="3" strokeLinecap="round">
          <path d="M126 179l58 22 43-33 55 29 39-30"/><path d="M150 260l42-59 35 47 55-51 31 47"/>
          <path d="M184 201l7 59 36-12 55 19"/><path d="M227 168l8 79 51-50"/>
        </g>
        <g fill="#fff" stroke="#8b79ce" strokeWidth="3">
          <circle cx="126" cy="179" r="7"/><circle cx="184" cy="201" r="7"/><circle cx="227" cy="168" r="7"/>
          <circle cx="282" cy="197" r="7"/><circle cx="321" cy="167" r="7"/><circle cx="227" cy="247" r="7"/>
          <circle cx="282" cy="266" r="7"/><circle cx="313" cy="243" r="7"/><circle cx="192" cy="260" r="7"/>
        </g>
      </svg>
    </div>
    <div className="welcome-visual-label label-top"><span className="visual-label-icon"><MapPinned size={16}/></span><span><small>GEOSPATIAL NETWORK</small><b>Connected infrastructure</b></span></div>
    <div className="welcome-visual-label label-bottom"><span className="visual-label-icon visual-label-alert"><Activity size={16}/></span><span><small>LIVE RISK OVERVIEW</small><b>Multi-hazard insights</b></span></div>
    <div className="welcome-hazard-dot hazard-dot-one"><Waves size={15}/></div>
    <div className="welcome-hazard-dot hazard-dot-two"><CloudSun size={15}/></div>
    <div className="welcome-visual-caption"><span className="caption-pulse"/>Mumbai · India</div>
  </div>;
}

const features = [
  { icon: MapPinned, title: 'Geospatial Intelligence', text: 'Explore critical infrastructure on an interactive map with connected location context.' },
  { icon: Sparkles, title: 'Predictive Risk Analysis', text: 'Compare backend risk outputs across heat, flood and geomagnetic scenarios.' },
  { icon: ShieldCheck, title: 'Infrastructure Resilience Planning', text: 'Understand dependencies and inspect how infrastructure risks may cascade.' },
];

export function WelcomePage() {
  return <div className="welcome-page" id="welcome">
    <header className="welcome-nav">
      <a className="welcome-brand" href="#welcome" aria-label="ResilMap home"><span className="welcome-brand-mark"><Globe2 size={24}/></span><span><b>ResilMap</b><small>Resilience intelligence</small></span></a>
      <nav aria-label="Welcome page navigation"><a href="#landing-about">About</a><a href="#landing-features">Features</a></nav>
      <a className="welcome-sign-in" href="#login">Sign In <ArrowRight size={16}/></a>
    </header>

    <main>
      <section className="welcome-hero" id="landing-about">
        <div className="welcome-copy">
          <div className="welcome-eyebrow"><span/>EARTH + SPACE WEATHER RESILIENCE</div>
          <h1>Understanding Risks.<br/><span>Building Resilience.</span></h1>
          <p>Explore how heat, flooding and space weather can affect the infrastructure communities depend on. ResilMap brings geospatial intelligence and risk insights together in one clear view.</p>
          <div className="welcome-actions"><a className="welcome-primary" href="#login">Get Started <ArrowRight size={17}/></a><a className="welcome-secondary" href="#landing-features">Explore ResilMap <ArrowDown size={16}/></a></div>
          <div className="welcome-proof"><span className="proof-icon"><Globe2 size={16}/></span><span>One connected view of urban infrastructure resilience</span></div>
        </div>
        <EarthNetworkIllustration/>
      </section>

      <section className="welcome-features" id="landing-features">
        <div className="welcome-section-heading"><div className="welcome-eyebrow"><span/>RESILIENCE, IN CONTEXT</div><h2>See the connections.<br/><span>Understand the risks.</span></h2><p>Bring infrastructure, hazards and risk information into a shared perspective.</p></div>
        <div className="welcome-feature-grid">{features.map(({ icon: Icon, title, text }, index) => <article className={`welcome-feature-card feature-tone-${index + 1}`} key={title}>
          <span className="welcome-feature-icon"><Icon size={22} strokeWidth={1.8}/></span><span className="feature-index">0{index + 1}</span><h3>{title}</h3><p>{text}</p><span className="feature-decoration" aria-hidden="true"/>
        </article>)}</div>
      </section>
    </main>

    <footer className="welcome-footer"><a className="welcome-brand" href="#welcome"><span className="welcome-brand-mark"><Globe2 size={21}/></span><span><b>ResilMap</b><small>Resilience intelligence</small></span></a><p>Geospatial infrastructure resilience intelligence for Mumbai.</p><span className="welcome-team-credit">A project by the ResilMap team</span><small className="welcome-copyright">© ResilMap · Earth + Space Weather Resilience</small></footer>
  </div>;
}

export function DemoLoginPage({ onSuccess }) {
  function handleSubmit(event) {
    event.preventDefault();
    const email = new FormData(event.currentTarget).get('email');
    onSuccess(String(email ?? '').trim());
  }

  return <main className="demo-login-page">
    <a className="welcome-brand login-brand" href="#welcome"><span className="welcome-brand-mark"><Globe2 size={24}/></span><span><b>ResilMap</b><small>Resilience intelligence</small></span></a>
    <section className="demo-login-card">
      <div className="demo-login-icon"><Globe2 size={24}/></div><div className="welcome-eyebrow"><span/>DEMO WORKSPACE</div>
      <h1>Welcome back</h1><p>Sign in to explore the ResilMap infrastructure dashboard.</p>
      <form onSubmit={handleSubmit}>
        <label>Email address<input type="email" name="email" autoComplete="email" placeholder="you@example.com" required/></label>
        <label>Password<input type="password" name="password" autoComplete="current-password" placeholder="Enter any demo password" required/></label>
        <button className="welcome-primary" type="submit">Sign In to ResilMap <ArrowRight size={17}/></button>
      </form>
      <p className="demo-login-note">Demo access only. Credentials are not sent to a server.</p>
      <a className="demo-login-back" href="#welcome">← Back to welcome page</a>
    </section>
  </main>;
}
