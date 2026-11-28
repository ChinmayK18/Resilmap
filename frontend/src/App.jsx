import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Dashboard } from './components/Dashboard/Dashboard.jsx';
import { LiveWeatherPanel } from './components/Dashboard/LiveWeatherPanel.jsx';
import { MlInsights } from './components/Dashboard/MlInsights.jsx';
import { HazardSelector } from './components/HazardSelector/HazardSelector.jsx';
import { ScenarioPresets, validateScenarioResponse } from './components/HazardSelector/ScenarioPresets.jsx';
import { MapPanel } from './components/Map/MapPanel.jsx';
import { RiskPanel } from './components/RiskPanel/RiskPanel.jsx';
import { SimulatorPanel } from './components/Simulator/SimulatorPanel.jsx';
import { AppShell } from './components/AppShell.jsx';
import { WelcomePage } from './components/WelcomePage.jsx';
import { AuthLoadingPage, ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage } from './components/AuthPages.jsx';
import { useAuth } from './auth/AuthContext.jsx';
import { getAssets, getAssetProfile, getDependencies, getHazardScenarios, getMlAnomalies, getMlEvents, getMlRisk, postRisk } from './services/api.js';
import { CrisisPlanner } from './components/CrisisPlanner/CrisisPlanner.jsx';
import { initialHazardSeverities } from './utils/hazards.js';
import './styles.css';

function readRoute() {
  const [route = '', query = ''] = window.location.hash.slice(1).split('?');
  return { route: route.split('/')[0], query };
}

function sameSeverities(left, right) {
  return left.heat === right.heat
    && left.flood === right.flood
    && left.geomagnetic === right.geomagnetic;
}

function readMlRecords(response, endpointName) {
  if (!Array.isArray(response.records) || typeof response.count !== 'number') {
    throw new Error(`${endpointName} did not return the documented count and records fields.`);
  }
  return { records: response.records, count: response.count };
}

function initialMlState() {
  return { status: 'loading', records: [], count: null, error: '' };
}

export default function App() {
  const { user, status: authStatus, logout } = useAuth();
  const [hazard, setHazard] = useState('Flood');
  const [draftSeverities, setDraftSeverities] = useState(initialHazardSeverities);
  const [committedSeverities, setCommittedSeverities] = useState(initialHazardSeverities);
  const [scenarios, setScenarios] = useState([]);
  const [scenarioStatus, setScenarioStatus] = useState('loading');
  const [scenarioError, setScenarioError] = useState('');
  const [scenarioRetry, setScenarioRetry] = useState(0);
  const [selectedScenarioKey, setSelectedScenarioKey] = useState(null);
  const [assets, setAssets] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [assetStatus, setAssetStatus] = useState('loading');
  const [assetError, setAssetError] = useState('');
  const [assetReload, setAssetReload] = useState(0);
  const [riskResult, setRiskResult] = useState(null);
  const [riskStatus, setRiskStatus] = useState('idle');
  const [riskError, setRiskError] = useState('');
  const [riskRetry, setRiskRetry] = useState(0);
  const [riskRequestRevision, setRiskRequestRevision] = useState(0);
  const [mlRefresh, setMlRefresh] = useState(0);
  const [anomalyState, setAnomalyState] = useState(initialMlState);
  const [aiRiskState, setAiRiskState] = useState(initialMlState);
  const [eventRiskState, setEventRiskState] = useState(initialMlState);
  const [showSimulator, setShowSimulator] = useState(() => window.location.hash === '#simulation');
  const [cascadeResult, setCascadeResult] = useState(null);
  const [dependencyGraph, setDependencyGraph] = useState(null);
  const [dependencyStatus, setDependencyStatus] = useState('idle');
  const [dependencyError, setDependencyError] = useState('');
  const [assetProfile, setAssetProfile] = useState(null);
  const [assetProfileStatus, setAssetProfileStatus] = useState('idle');
  const [page, setPage] = useState(() => readRoute().route || 'welcome');
  const latestRiskRequest = useRef(0);

  useEffect(() => {
    const updatePage = () => {
      const { route } = readRoute();
      if (route === 'simulation') {
        setShowSimulator(true);
        setPage('map');
      } else {
        setPage(route || 'welcome');
      }
    };
    window.addEventListener('hashchange', updatePage);
    return () => window.removeEventListener('hashchange', updatePage);
  }, []);

  useEffect(() => {
    if (authStatus !== 'ready') return;
    const route = readRoute().route;
    const authRoutes = ['login', 'register', 'forgot-password', 'reset-password'];
    const protectedRoutes = ['dashboard', 'map', 'simulation', 'ml', 'crisis', 'weather', 'reports', 'about'];
    if (user && (!route || route === 'welcome' || authRoutes.includes(route))) {
      window.location.hash = 'dashboard';
      setPage('dashboard');
    } else if (!user && protectedRoutes.includes(route)) {
      window.location.hash = 'login';
      setPage('login');
    }
  }, [authStatus, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    setDependencyStatus('loading');
    getDependencies({ includeScenario: true, signal: controller.signal })
      .then((graph) => { setDependencyGraph(graph); setDependencyStatus('success'); setDependencyError(''); })
      .catch((error) => { if (error.name !== 'AbortError') { setDependencyGraph(null); setDependencyStatus('error'); setDependencyError(error.message || 'Unable to load dependency data.'); } });
    return () => controller.abort();
  }, [user]);

  useEffect(() => {
    if (!user || !selectedId) { setAssetProfile(null); setAssetProfileStatus('idle'); return undefined; }
    const controller = new AbortController();
    let current = true;
    setAssetProfile(null); setAssetProfileStatus('loading');
    getAssetProfile(selectedId, { signal: controller.signal })
      .then((profile) => { if (current) { setAssetProfile(profile); setAssetProfileStatus('success'); } })
      .catch((error) => { if (current && error.name !== 'AbortError') { setAssetProfile(null); setAssetProfileStatus('error'); } });
    return () => { current = false; controller.abort(); };
  }, [selectedId, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    setScenarioStatus('loading');
    setScenarioError('');

    getHazardScenarios({ signal: controller.signal })
      .then((response) => {
        setScenarios(validateScenarioResponse(response));
        setScenarioStatus('success');
      })
      .catch((error) => {
        if (error.name === 'AbortError') return;
        setScenarios([]);
        setSelectedScenarioKey(null);
        setScenarioStatus('error');
        setScenarioError(error.message || 'Unable to load backend hazard scenarios.');
      });

    return () => controller.abort();
  }, [scenarioRetry, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    let current = true;
    setAnomalyState({ status: 'loading', records: [], count: null, error: '' });

    getMlAnomalies({ top: 50, signal: controller.signal })
      .then((response) => {
        if (!current) return;
        setAnomalyState({ status: 'success', ...readMlRecords(response, 'ML anomalies'), error: '' });
      })
      .catch((error) => {
        if (!current || error.name === 'AbortError') return;
        setAnomalyState({ status: 'error', records: [], count: null, error: error.message || 'Unable to load ML anomalies.' });
      });

    return () => {
      current = false;
      controller.abort();
    };
  }, [mlRefresh, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    let current = true;
    setAiRiskState({ status: 'loading', records: [], count: null, error: '' });

    getMlRisk({ top: 50, hazardType: hazard, signal: controller.signal })
      .then((response) => {
        if (!current) return;
        setAiRiskState({ status: 'success', ...readMlRecords(response, 'AI risk rankings'), error: '' });
      })
      .catch((error) => {
        if (!current || error.name === 'AbortError') return;
        setAiRiskState({ status: 'error', records: [], count: null, error: error.message || 'Unable to load AI risk rankings.' });
      });

    return () => {
      current = false;
      controller.abort();
    };
  }, [hazard, mlRefresh, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    let current = true;
    setEventRiskState({ status: 'loading', records: [], count: null, error: '' });

    getMlEvents({ top: 50, hazardType: hazard, signal: controller.signal })
      .then((response) => {
        if (!current) return;
        setEventRiskState({ status: 'success', ...readMlRecords(response, 'Historical event risk'), error: '' });
      })
      .catch((error) => {
        if (!current || error.name === 'AbortError') return;
        setEventRiskState({ status: 'error', records: [], count: null, error: error.message || 'Unable to load historical event risk.' });
      });

    return () => {
      current = false;
      controller.abort();
    };
  }, [hazard, mlRefresh, user]);

  useEffect(() => {
    if (!user) return undefined;
    const controller = new AbortController();
    setAssetStatus('loading');
    setAssetError('');

    getAssets({ signal: controller.signal })
      .then((response) => {
        if (!Array.isArray(response.assets)) {
          throw new Error('The assets response did not contain an assets array.');
        }
        setAssets(response.assets);
        setSelectedId((currentId) => (
          response.assets.some((asset) => asset.Asset_ID === currentId)
            ? currentId
            : response.assets.find((asset) => asset.Latitude != null && asset.Longitude != null)?.Asset_ID
              ?? response.assets[0]?.Asset_ID
              ?? null
        ));
        setAssetStatus('success');
      })
      .catch((error) => {
        if (error.name === 'AbortError') return;
        setAssets([]);
        setSelectedId(null);
        setAssetStatus('error');
        setAssetError(error.message || 'Unable to load infrastructure assets.');
      });

    return () => controller.abort();
  }, [assetReload, user]);

  useEffect(() => {
    if (assetStatus !== 'success' || !user) return undefined;

    const controller = new AbortController();
    const requestId = ++latestRiskRequest.current;
    setRiskStatus('loading');
    setRiskError('');
    setRiskResult(null);

    postRisk(committedSeverities, { signal: controller.signal })
      .then((result) => {
        if (requestId !== latestRiskRequest.current) return;
        if (!Array.isArray(result.assets)) {
          throw new Error('The risk response did not contain an assets array.');
        }
        if (!result.summary?.overall || !result.summary?.levels || !Array.isArray(result.alerts)) {
          throw new Error('The risk response is missing its documented summary or alerts data.');
        }
        setRiskResult(result);
        setRiskStatus('success');
      })
      .catch((error) => {
        if (error.name === 'AbortError' || requestId !== latestRiskRequest.current) return;
        setRiskResult(null);
        setRiskStatus('error');
        setRiskError(error.message || 'Unable to calculate live risk.');
      });

    return () => {
      controller.abort();
      if (requestId === latestRiskRequest.current) latestRiskRequest.current += 1;
    };
  }, [assetStatus, committedSeverities, riskRequestRevision, riskRetry, user]);

  const riskByAssetId = useMemo(
    () => new Map((riskResult?.assets ?? []).map((record) => [record.Asset_ID, record])),
    [riskResult],
  );

  const selectedAsset = assets.find((asset) => asset.Asset_ID === selectedId) ?? null;
  const selectedRisk = selectedId ? riskByAssetId.get(selectedId) ?? null : null;
  const selectedAnomaly = selectedId
    ? anomalyState.records.find((record) => record.Asset_ID === selectedId && record.Hazard_Type === hazard) ?? null
    : null;

  const commitSeverities = useCallback((nextSeverities) => {
    setDraftSeverities(nextSeverities);
    const matchingScenario = scenarios.find((scenario) => sameSeverities(scenario.values, nextSeverities));
    setSelectedScenarioKey(matchingScenario?.key ?? null);
    setCommittedSeverities((current) => (
      sameSeverities(current, nextSeverities) ? current : nextSeverities
    ));
  }, [scenarios]);

  const updateDraftSeverities = useCallback((nextSeverities) => {
    setDraftSeverities(nextSeverities);
    const matchingScenario = scenarios.find((scenario) => sameSeverities(scenario.values, nextSeverities));
    setSelectedScenarioKey(matchingScenario?.key ?? null);
  }, [scenarios]);

  function selectScenario(scenario) {
    setDraftSeverities(scenario.values);
    setCommittedSeverities(scenario.values);
    setSelectedScenarioKey(scenario.key);
    setRiskRequestRevision((revision) => revision + 1);
  }

  function selectHazard(nextHazard) {
    setHazard(nextHazard);
  }

  const apiOnline = assetStatus !== 'error' && riskStatus !== 'error';
  const exportCsv = () => {
    const columns = ['Asset_ID', 'Asset_Name', 'Asset_Type', 'Latitude', 'Longitude', 'Risk_Score', 'Risk_Level'];
    const rows = assets.map((asset) => {
      const risk = riskByAssetId.get(asset.Asset_ID) ?? {};
      return [asset.Asset_ID, asset.Asset_Name, asset.Asset_Type, asset.Latitude, asset.Longitude, risk.Risk_Score, risk.Risk_Level];
    });
    const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
    const csv = [columns, ...rows].map((row) => row.map(escape).join(',')).join('\r\n');
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = 'resilmap-assets.csv'; anchor.click(); URL.revokeObjectURL(url);
  };

  if (authStatus !== 'ready') return <AuthLoadingPage/>;
  if (!user) {
    if (page === 'login') return <LoginPage/>;
    if (page === 'register') return <RegisterPage/>;
    if (page === 'forgot-password') return <ForgotPasswordPage/>;
    if (page === 'reset-password') return <ResetPasswordPage/>;
    return <WelcomePage/>;
  }

  return <AppShell page={page} apiOnline={apiOnline} userEmail={user.email} onLogout={async () => { await logout(); window.location.hash = 'welcome'; }}><div className="dashboard-wrap">
      {page === 'dashboard' && <>
        <div className="page-heading">
          <div>
            <div className="eyebrow"><span className="eyebrow-line" /> RESILIENCE OVERVIEW</div>
            <h1>Mumbai <span className="heading-period">/</span> City view</h1>
            <p className="page-subtitle">Infrastructure risk overview across Greater Mumbai</p>
          </div>
          <div className="region-pill"><span className="pin-icon">⌖</span><span><small>MONITORING REGION</small><b>Mumbai, Maharashtra</b></span><span className="chevron">⌄</span></div>
        </div>

        <ScenarioPresets scenarios={scenarios} status={scenarioStatus} error={scenarioError} selectedKey={selectedScenarioKey} onSelect={selectScenario} onRetry={() => setScenarioRetry((retry) => retry + 1)}/>

        {assetStatus === 'error' && <div className="api-state api-error" role="alert"><span>{assetError}</span><button type="button" onClick={() => setAssetReload((reload) => reload + 1)}>Retry asset request</button></div>}
        {assetStatus === 'loading' && <div className="api-state" role="status">Loading infrastructure assets from the ResilMap API…</div>}

        {riskStatus === 'error' && <div className="api-state api-error" role="alert"><span>{riskError}</span><button type="button" onClick={() => setRiskRetry((retry) => retry + 1)}>Retry risk request</button></div>}
        {riskStatus === 'loading' && <div className="api-state" role="status">Updating live risk results…</div>}

        <Dashboard
          assets={assets}
          summary={riskResult?.summary ?? null}
          alerts={riskResult?.alerts ?? []}
          assetStatus={assetStatus}
          riskStatus={riskStatus}
          anomalyState={anomalyState}
          cascadeResult={cascadeResult}
        />
      </>}
      {page === 'map' && <>
        <div className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>GEOSPATIAL ANALYSIS</div><h1>Map &amp; Simulation</h1><p className="page-subtitle">Explore infrastructure risk and run cascade scenarios without leaving the map</p></div></div>
        <ScenarioPresets scenarios={scenarios} status={scenarioStatus} error={scenarioError} selectedKey={selectedScenarioKey} onSelect={selectScenario} onRetry={() => setScenarioRetry((retry) => retry + 1)}/>
        <HazardSelector value={hazard} onChange={selectHazard} severities={draftSeverities} onSeverityChange={updateDraftSeverities} onCommit={commitSeverities}/>
        {riskStatus === 'error' && <div className="api-state api-error" role="alert"><span>{riskError}</span><button onClick={() => setRiskRetry((n) => n + 1)}>Retry risk request</button></div>}
        <div className="workspace-tabs" role="tablist" aria-label="Map workspace panel">
          <button type="button" role="tab" aria-selected={!showSimulator} className={!showSimulator ? 'is-active' : ''} onClick={() => setShowSimulator(false)}>Asset details</button>
          <button type="button" role="tab" aria-selected={showSimulator} className={showSimulator ? 'is-active' : ''} onClick={() => setShowSimulator(true)}>What-if simulation</button>
        </div>
        <section className="workspace-grid map-workspace"><MapPanel assets={assets} riskByAssetId={riskByAssetId} selectedId={selectedId} onSelect={setSelectedId} hazard={hazard} assetStatus={assetStatus} riskStatus={riskStatus} cascadeResult={cascadeResult} dependencyGraph={dependencyGraph} dependencyStatus={dependencyStatus} dependencyError={dependencyError}/><div className="side-column">{showSimulator ? <SimulatorPanel hazard={hazard} onClose={() => setShowSimulator(false)} onResultChange={setCascadeResult}/> : <RiskPanel asset={selectedAsset} risk={selectedRisk} hazard={hazard} severity={committedSeverities[hazard.toLowerCase()]} riskStatus={riskStatus} mlRecord={selectedAnomaly} mlStatus={anomalyState.status} mlError={anomalyState.error} profile={assetProfile} profileStatus={assetProfileStatus} onSimulate={() => setShowSimulator(true)}/>}</div></section>
      </>}
      {page === 'crisis' && <CrisisPlanner assets={assets} scenarios={scenarios} scenarioStatus={scenarioStatus} scenarioError={scenarioError} selectedScenarioKey={selectedScenarioKey} onSelectScenario={selectScenario} onScenarioRetry={() => setScenarioRetry((retry) => retry + 1)} hazard={hazard} onHazardChange={selectHazard} severities={draftSeverities} onSeverityChange={updateDraftSeverities} onCommitSeverities={commitSeverities}/>}
      {page === 'ml' && <><div className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>MODEL OUTPUTS</div><h1>ML Insights</h1><p className="page-subtitle">Precomputed anomaly, risk ranking and historical event records</p></div></div><MlInsights anomalyState={anomalyState} aiRiskState={aiRiskState} eventState={eventRiskState} hazard={hazard} onRefresh={() => setMlRefresh((n) => n + 1)}/></>}
      {page === 'weather' && <><div className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>ENVIRONMENTAL CONDITIONS</div><h1>Weather intelligence</h1><p className="page-subtitle">Live weather availability and hazard scores from the connected service</p></div></div><LiveWeatherPanel/><section className="weather-scope-grid"><article className="panel about-card"><h2>Historical weather</h2><p>No historical weather endpoint is currently exposed to this frontend, so there are no historical observations to display.</p></article><article className="panel about-card"><h2>Space weather</h2><p>The current weather service does not return a live geomagnetic or space-weather feed. No severity values are shown without source data.</p></article></section></>}
      {page === 'reports' && <><div className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>DATA EXPORTS</div><h1>Reports</h1><p className="page-subtitle">Download reports from currently loaded backend records</p></div></div><section className="report-grid"><article className="panel report-card"><span className="report-icon">▤</span><h2>Infrastructure &amp; risk CSV</h2><p>One row per loaded asset, including risk fields when returned by the risk endpoint.</p><button className="simulate-button" onClick={exportCsv} disabled={assetStatus !== 'success'}>Download CSV <span>↓</span></button></article><article className="panel report-card"><span className="report-icon">▧</span><h2>Dashboard PDF</h2><p>Print the current dashboard view and choose “Save as PDF” in your browser.</p><button className="simulate-button" onClick={() => window.print()}>Print / Save PDF <span>↗</span></button></article></section></>}
      {page === 'about' && <><div className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>PROJECT PROFILE</div><h1>About ResilMap</h1><p className="page-subtitle">An urban infrastructure resilience intelligence platform</p></div></div><section className="about-grid"><article className="panel about-card"><h2>Project overview</h2><p>ResilMap brings together geospatial infrastructure records, hazard scenario analysis, precomputed machine learning outputs and historical cascade simulations for Mumbai.</p><h3>Objectives</h3><p>Support exploration of infrastructure exposure and dependencies, and make backend risk outputs easier to inspect.</p></article><article className="panel about-card"><h2>Architecture &amp; technologies</h2><p>React frontend · Leaflet maps · ResilMap API · backend risk and cascade services · precomputed ML records</p><p className="data-note">Displayed scores and records are provided by connected backend services. This interface does not generate model outputs.</p><h3>Team</h3><p>Team profiles were not available in the existing project data.</p></article></section></>}
      {page !== 'dashboard' && !['map','crisis','ml','weather','reports','about'].includes(page) && <><h1>Page not found</h1><a href="#dashboard">Return to dashboard</a></>}
      <footer className="page-footer"><span>RESILMAP <b>·</b> MUMBAI URBAN RESILIENCE</span><span>Live values shown when returned by connected services</span></footer>
    </div></AppShell>;
}
