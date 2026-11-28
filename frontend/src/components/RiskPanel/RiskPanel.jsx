function Meter({ label, value, max = 1 }) {
  const width = Math.max(3, Math.min((Number(value) / max) * 100, 100));
  return <div className="factor-row"><div className="factor-label"><span>{label}</span><b>{value}</b></div><div className="factor-track"><i style={{ width: `${width}%` }} /></div></div>;
}

export function RiskPanel({ asset, risk, hazard, severity, riskStatus, mlRecord, mlStatus, mlError, profile, profileStatus, onSimulate }) {
  if (!asset) {
    return <section className="panel risk-panel"><div className="panel-heading"><div><div className="panel-title"><span className="title-icon">◉</span><h2>Selected asset</h2></div><p>Asset risk profile</p></div></div><div className="risk-state">Choose a located asset marker to inspect its backend record.</div></section>;
  }

  const level = risk?.Risk_Level;
  const category = level?.toLowerCase() ?? 'unknown';
  const hazardRisk = risk?.Hazard_Risks?.[hazard];

  return <section className="panel risk-panel">
    <div className="panel-heading"><div><div className="panel-title"><span className="title-icon">◉</span><h2>Selected asset</h2></div><p>Live backend asset and risk record</p></div>{level && <span className={`risk-badge badge-${category}`}><i />{level}</span>}</div>
    <div className="selected-asset"><span className={`asset-glyph glyph-${asset.Asset_Type.toLowerCase().replace(' ', '-')}`}>{asset.Asset_Type === 'Substation' ? 'ϟ' : asset.Asset_Type === 'Hospital' ? '+' : '▥'}</span><div className="selected-asset-name"><small>{asset.Asset_Type.toUpperCase()} <span>·</span> {asset.Asset_ID}</small><b>{asset.Asset_Name}</b></div></div>

    <details className="asset-profile-details"><summary>Asset profile &amp; dependencies</summary>
      {profileStatus === 'loading' && <p className="risk-state" role="status">Loading backend asset profile…</p>}
      {profileStatus === 'error' && <p className="risk-state">Backend profile and dependency details are unavailable.</p>}
      {profile?.asset && <><dl className="asset-profile-facts">{[['Sector', profile.asset.sector], ['Data quality', profile.asset.data_quality], ['Source', profile.asset.source], ['Source date', profile.asset.source_date], ['Criticality', profile.asset.criticality], ['Criticality basis', profile.asset.criticality_basis], ['Operational status', profile.asset.status_known == null ? 'Unknown' : profile.asset.status_known ? 'Known' : 'Unknown']].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? 'Not returned'}</dd></div>)}</dl>
        {['depends_on', 'supplies'].map((key) => <div className="asset-dependency-list" key={key}><b>{key === 'depends_on' ? 'Depends on' : 'Supplies'}</b>{(profile[key] ?? []).length ? profile[key].map((edge) => <p key={edge.edge_id}>{edge.other_asset?.name || edge.other_asset?.asset_id} · {edge.dependency_type} <i className={`edge-evidence evidence-${edge.evidence_status}`}>{edge.evidence_status}</i>{edge.notes && <small>{edge.notes}</small>}</p>) : <p>No {key === 'depends_on' ? 'incoming' : 'outgoing'} dependency links returned.</p>}</div>)}
      </>}
    </details>

    {(riskStatus === 'idle' || riskStatus === 'loading') && <div className="risk-state" role="status">Waiting for live risk response…</div>}
    {riskStatus === 'error' && <div className="risk-state risk-state-error" role="alert">Live risk data is unavailable. No mock risk values are shown.</div>}
    {riskStatus === 'success' && !risk && <div className="risk-state">The risk response did not include this asset.</div>}

    {riskStatus === 'success' && risk && <>
      <div className={`score-block score-${category}`}><div><small>COMBINED RISK SCORE</small><div className="score-number">{risk.Risk_Score}<span>/100</span></div></div>{level && <div className="score-ring" style={{ '--score': `${risk.Risk_Score}%` }}><span>{level}</span></div>}</div>
      <div className="risk-details">
        <div className="detail-row"><span>{hazard} risk component</span><b>{hazardRisk ?? 'Not returned'}</b></div>
        <div className="detail-row"><span>{hazard} severity input</span><b>{severity}</b></div>
        <div className="detail-row"><span>Capacity (source value)</span><b>{asset.Capacity ?? '—'}</b></div>
        <div className="factor-heading">LIVE RISK FACTORS <span>FROM POST /API/RISK</span></div>
        {risk.Exposure != null ? <Meter label="Exposure" value={risk.Exposure} /> : <div className="detail-row"><span>Exposure</span><b>Not returned</b></div>}
        {risk.Dependency_Factor != null ? <Meter label="Dependency factor" value={risk.Dependency_Factor} max={1.5} /> : <div className="detail-row"><span>Dependency factor</span><b>Not returned</b></div>}
        {risk.Vulnerability != null ? <Meter label="Vulnerability" value={risk.Vulnerability} /> : <div className="detail-row"><span>Vulnerability</span><b>Not included in live risk response</b></div>}
      </div>
    </>}

    <div className="ml-summary"><span className="ml-orb">✦</span><div><small>PRECOMPUTED ML ANOMALY</small>
      {mlStatus === 'loading' && <b role="status">Loading anomaly results…</b>}
      {mlStatus === 'error' && <b className="ml-error-text" role="alert">{mlError || 'Anomaly results unavailable.'}</b>}
      {mlStatus === 'success' && mlRecord && <><b>Anomaly flagged · {mlRecord.ML_Anomaly}</b><span>ML anomaly score <strong>{formatScore(mlRecord.ML_Anomaly_Score)}</strong></span></>}
      {mlStatus === 'success' && !mlRecord && <><b>No matching flagged record in top 50</b><span>Flagged-only endpoint; no match does not mean normal.</span></>}
    </div>{mlStatus === 'success' && mlRecord && <span className="ml-flag flagged">FLAG</span>}</div>
    <button type="button" className="simulate-button" onClick={onSimulate}><span>◎</span> Explore what-if scenario <i>↗</i></button>
    <p className="panel-disclaimer">ML values are precomputed backend output, not a live model run. Missing matches are not interpreted as safe.</p>
  </section>;
}

function formatScore(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(3) : '—';
}
