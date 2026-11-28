import { Activity, ArrowUpRight, CloudSun, MapPinned, Sparkles } from 'lucide-react';
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts';

const numberFormat = new Intl.NumberFormat('en-IN');
const riskLevels = [
  { key: 'Critical', color: '#e34f5a' },
  { key: 'High', color: '#f08b37' },
  { key: 'Moderate', color: '#edc344' },
  { key: 'Low', color: '#2aaf70' },
];

function SummaryCard({ label, value, detail, tone, icon, trend, href }) {
  return <a className={`summary-card tone-${tone}`} href={href}>
    <div className="summary-card-top"><span className="summary-label">{label}</span><span className="summary-icon">{icon}</span></div>
    <div className="summary-value-row"><strong>{value}</strong>{trend && <span className={`summary-trend ${trend.tone}`}>{trend.label}</span>}</div>
    <div className="summary-detail">{detail}</div><span className="card-accent" />
  </a>;
}

function RiskDistribution({ summary, riskStatus }) {
  const data = riskLevels.flatMap(({ key, color }) => {
    const value = summary?.levels?.[key];
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? [{ name: key, value, color }] : [];
  });
  const total = data.reduce((sum, item) => sum + item.value, 0);

  return <section className="panel executive-panel" aria-labelledby="risk-distribution-title">
    <div className="panel-heading"><div><div className="panel-title"><span className="title-icon">◉</span><h2 id="risk-distribution-title">Infrastructure risk distribution</h2></div><p>Asset counts by risk level · current backend response</p></div><a className="panel-link" href="#map" aria-label="Open Map and Simulation"><ArrowUpRight size={16}/></a></div>
    {riskStatus === 'loading' && <div className="executive-empty" role="status">Loading risk distribution…</div>}
    {riskStatus === 'error' && <div className="executive-empty" role="status">Risk distribution is unavailable until the API responds.</div>}
    {riskStatus === 'success' && total === 0 && <div className="executive-empty">No risk-level counts were returned.</div>}
    {riskStatus === 'success' && total > 0 && <div className="distribution-content">
      <div className="distribution-chart"><ResponsiveContainer width="100%" height={160}><PieChart><Pie data={data.filter((item) => item.value > 0)} dataKey="value" nameKey="name" innerRadius={48} outerRadius={68} paddingAngle={2} stroke="none">{data.filter((item) => item.value > 0).map((item) => <Cell key={item.name} fill={item.color}/>)}</Pie><Tooltip formatter={(value, name) => [numberFormat.format(value), name]}/></PieChart></ResponsiveContainer><div className="distribution-total"><b>{numberFormat.format(total)}</b><span>assets</span></div></div>
      <div className="distribution-legend">{riskLevels.map(({ key, color }) => {
        const count = data.find((item) => item.name === key)?.value;
        return <div className="distribution-level" key={key}><span><i style={{ backgroundColor: color }}/>{key}</span><b>{count == null ? '—' : numberFormat.format(count)}</b></div>;
      })}</div>
    </div>}
  </section>;
}

function RecentActivity({ assets, assetStatus, summary, riskStatus, anomalyState, cascadeResult }) {
  const items = [];
  if (cascadeResult?.scenario) {
    items.push({ icon: '◎', tone: 'violet', title: 'Cascade simulation completed', detail: `${cascadeResult.scenario.hazard_type} · ${cascadeResult.scenario.failed_substation}${cascadeResult.scenario.event_date ? ` · ${cascadeResult.scenario.event_date}` : ''}`, value: `${cascadeResult.summary?.hospitals_affected ?? cascadeResult.affected_hospitals?.length ?? 0} hospitals affected` });
  }
  if (riskStatus === 'success' && summary?.overall) {
    items.push({ icon: '◉', tone: 'blue', title: 'Risk assessment updated', detail: `${summary.overall.level ?? 'Risk level unavailable'} · current response`, value: `${summary.overall.score ?? '—'} / 100` });
  }
  if (anomalyState.status === 'success') {
    items.push({ icon: '✦', tone: 'amber', title: 'Anomaly records available', detail: 'Precomputed ML endpoint', value: numberFormat.format(anomalyState.count ?? 0) });
  }
  if (assetStatus === 'success') {
    items.push({ icon: '▦', tone: 'green', title: 'Infrastructure inventory loaded', detail: 'Backend asset response', value: `${numberFormat.format(assets.length)} assets` });
  }

  return <section className="panel executive-panel activity-panel" aria-labelledby="recent-activity-title">
    <div className="panel-heading"><div><div className="panel-title"><span className="title-icon"><Activity size={16}/></span><h2 id="recent-activity-title">Recent activity</h2></div><p>Latest system responses · this session</p></div></div>
    {items.length ? <div className="activity-list">{items.slice(0, 4).map((item, index) => <article className="activity-item" key={`${item.title}-${index}`}>
      <span className={`activity-icon tone-${item.tone}`}>{item.icon}</span><div className="activity-copy"><b>{item.title}</b><span>{item.detail}</span></div><strong>{item.value}</strong>
    </article>)}</div> : <div className="executive-empty">Activity will appear as API responses arrive.</div>}
  </section>;
}

const quickLinks = [
  { href: '#map', title: 'Map & Simulation', text: 'Explore assets and run cascade scenarios.', icon: MapPinned, tone: 'blue' },
  { href: '#ml', title: 'ML Insights', text: 'Review anomalies, risk rankings and event analysis.', icon: Sparkles, tone: 'violet' },
  { href: '#weather', title: 'Weather', text: 'Check live weather and available hazard scores.', icon: CloudSun, tone: 'amber' },
];

export function Dashboard({ assets, summary, alerts, assetStatus, riskStatus, anomalyState, cascadeResult }) {
  const typeCounts = assets.reduce((result, asset) => {
    result[asset.Asset_Type] = (result[asset.Asset_Type] ?? 0) + 1;
    return result;
  }, {});
  const locatedCount = assets.filter((asset) => asset.Latitude != null && asset.Longitude != null).length;
  const criticalDisplay = riskStatus === 'loading' ? '…' : riskStatus === 'success' ? numberFormat.format(summary?.levels?.Critical ?? 0) : '—';
  const assetCountDisplay = assetStatus === 'loading' ? '…' : assetStatus === 'success' ? numberFormat.format(assets.length) : '—';
  const locatedCountDisplay = assetStatus === 'loading' ? '…' : assetStatus === 'success' ? numberFormat.format(locatedCount) : '—';

  return <>
    <section className="summary-grid" aria-label="Executive risk summary">
      <SummaryCard href="#map" label="OVERALL RISK SCORE" value={riskStatus === 'loading' ? '…' : summary?.overall?.score ?? '—'} detail={summary?.overall?.level ? `Combined live risk · ${summary.overall.level}` : 'Live risk summary'} tone="amber" icon="◌" trend={summary?.overall?.level ? { label: summary.overall.level.toUpperCase(), tone: 'trend-neutral' } : null}/>
      <SummaryCard href="#map" label="CRITICAL ASSETS" value={criticalDisplay} detail="From backend risk-level counts" tone="coral" icon="△"/>
      <SummaryCard href="#ml" label="FLAGGED ANOMALIES" value={anomalyState.status === 'loading' ? '…' : anomalyState.status === 'success' ? numberFormat.format(anomalyState.count) : '—'} detail={anomalyState.status === 'success' ? 'Global count · all hazards' : 'Global backend ML results'} tone="violet" icon="⌁"/>
      <SummaryCard href="#map" label="MONITORED ASSETS" value={assetCountDisplay} detail="Assets returned by backend" tone="teal" icon="◈"/>
    </section>

    <section className="infra-strip" aria-label="Infrastructure summary">
      <div className="infra-intro"><span className="infra-icon">▦</span><span><b>Infrastructure</b><small>Counts from the backend assets response</small></span></div>
      <div className="infra-stats">
        <div className="infra-stat"><span className="type-dot dot-substation"/><b>{assetStatus === 'success' ? numberFormat.format(typeCounts.Substation ?? 0) : '—'}</b><span>Substations</span></div>
        <div className="infra-stat"><span className="type-dot dot-hospital"/><b>{assetStatus === 'success' ? numberFormat.format(typeCounts.Hospital ?? 0) : '—'}</b><span>Hospitals</span></div>
        <div className="infra-stat"><span className="type-dot dot-power"/><b>{assetStatus === 'success' ? numberFormat.format(typeCounts['Power Station'] ?? 0) : '—'}</b><span>Power stations</span></div>
      </div>
      <a className="coverage-label" href="#map"><i/>{locatedCountDisplay} with coordinates <ArrowUpRight size={13}/></a>
    </section>

    {riskStatus === 'success' && <section className="alerts-strip" aria-label="Recent risk alerts">
      <div className="alerts-heading"><span className="alert-mark">!</span><span><b>Recent risk alerts</b><small>High and Critical assets · current backend response</small></span><strong>{alerts.length}</strong><a className="panel-link" href="#map" aria-label="Open Map and Simulation"><ArrowUpRight size={15}/></a></div>
      {alerts.length > 0 ? <div className="alerts-list">{alerts.slice(0, 5).map((alert) => <div className="alert-item" key={alert.asset_id}><span className={`alert-level alert-${alert.risk_level.toLowerCase()}`}/><span>{alert.message}</span></div>)}</div> : <p className="alerts-empty">No High or Critical assets in the current risk response.</p>}
    </section>}

    <section className="executive-grid" aria-label="Executive overview analysis">
      <RiskDistribution summary={summary} riskStatus={riskStatus}/>
      <RecentActivity assets={assets} assetStatus={assetStatus} summary={summary} riskStatus={riskStatus} anomalyState={anomalyState} cascadeResult={cascadeResult}/>
    </section>

    <section className="quick-access-section" aria-labelledby="quick-access-title">
      <div className="quick-access-heading"><div><div className="panel-title"><span className="title-icon">↗</span><h2 id="quick-access-title">Quick access</h2></div><p>Go to a workspace for detailed analysis</p></div></div>
      <div className="quick-access-grid">{quickLinks.map(({ href, title, text, icon: Icon, tone }) => <a key={href} className="quick-access-card" href={href}><span className={`quick-access-icon ${tone}`}><Icon size={19}/></span><span className="quick-access-copy"><b>{title}</b><small>{text}</small></span><ArrowUpRight size={16} className="quick-access-arrow"/></a>)}</div>
    </section>

    {assetStatus === 'success' && assets.length === 0 && <div className="api-state" role="status">The backend returned no infrastructure assets.</div>}
  </>;
}
