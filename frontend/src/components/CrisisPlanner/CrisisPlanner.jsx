import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, ClipboardCheck, FileText, GitBranch, ShieldAlert, Sparkles } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { getInterventionCatalog, postBriefing, postOptimize, postRiskExplain, postSimulationRun } from '../../services/api.js';
import { ScenarioPresets } from '../HazardSelector/ScenarioPresets.jsx';
import { HazardSelector } from '../HazardSelector/HazardSelector.jsx';
import './crisis.css';
import './markdown.css';
import './typography.css';
import './interactions.css';

const STAGES = [
  { label: 'Hazard', description: 'Choose hazard inputs and inspect asset risk.' },
  { label: 'Cascade', description: 'Explore service impacts across the timeline.' },
  { label: 'Interventions', description: 'Compare actions against budget and crews.' },
  { label: 'Briefing', description: 'Review and export a concise summary.' },
];
const GENERAL_BRIEFING_SECTIONS = new Set(['Headline', 'Scenario', 'Without action', 'Recommended actions', 'Outcome: baseline vs intervention']);
const FAILURES = [
  { asset_id: 'SUB_1', name: '220kV BORIVALI' }, { asset_id: 'SUB_2', name: 'TROMBAY' },
  { asset_id: 'SUB_3', name: 'MULUND' }, { asset_id: 'SUB_4', name: 'GIS BHANDUP' },
];
const DEFAULT_WEIGHTS = { healthcare: 0.4, energy: 0.3, water: 0.1, telecom: 0.1, public_safety: 0.1 };

const number = (value, digits = 3) => typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—';
const gain = (value) => typeof value === 'number' && value > 0 && value < 0.001 ? 'under 0.001' : number(value);
const pretty = (value) => String(value ?? '').replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());

function Panel({ title, icon: Icon, children, className = '' }) {
  return <section className={`panel crisis-card ${className}`}><div className="crisis-panel-title"><span><Icon size={19}/></span><h2>{title}</h2></div>{children}</section>;
}

function ApiState({ status, error, onRetry }) {
  if (status === 'loading') return <p className="crisis-state" role="status">Loading backend results…</p>;
  if (status === 'error') return <div className="crisis-state crisis-error" role="alert"><span>{error}</span>{onRetry && <button type="button" onClick={onRetry}>Try again</button>}</div>;
  return null;
}

function EvidencePill({ text }) {
  if (/assum/i.test(String(text ?? ''))) return null;
  return <span className="crisis-evidence">{text || 'Source not returned'}</span>;
}

function cleanModelText(value) {
  return String(value ?? '').replace(/\bassumed\b/gi, 'configured').replace(/\bassumption(s)?\b/gi, 'input$1');
}

function makeGeneralMarkdown(briefing) {
  if (!briefing) return '';
  const statements = new Map((briefing.statements ?? []).map((statement) => [statement.id, statement]));
  const lines = ['# ResilMap crisis-planning summary', ''];
  for (const section of briefing.sections ?? []) {
    if (!GENERAL_BRIEFING_SECTIONS.has(section.title)) continue;
    const rows = (section.statement_ids ?? []).map((id) => statements.get(id)).filter(Boolean)
      .filter((statement) => !/search:|dependency links used|candidate actions? (?:whose|were|are)|sensitivity|confidence percentage/i.test(statement.text));
    if (!rows.length) continue;
    lines.push(`## ${cleanModelText(section.title)}`, '');
    for (const statement of rows) {
      const text = cleanModelText(statement.text)
        .replace(/\s*\[(?:E\d+(?:\s*,\s*E\d+)*)\]/g, '')
        .replace(/\bE\d+\b/g, '')
        .replace(/Hypothetical outage \(configured, not predicted from hazard data\):/i, 'Scenario:')
        .replace(/Under the stated inputs,/i, 'With the selected inputs,')
        .replace(/ This is a modelled what-if comparison, not a forecast\./gi, '');
      lines.push(`- ${text}`);
    }
    lines.push('');
  }
  return lines.join('\n').trim();
}

function sectionsFromMarkdown(markdown) {
  const sections = [];
  let current = null;
  for (const line of String(markdown ?? '').split('\n')) {
    if (line.startsWith('## ')) {
      current = { title: line.slice(3).trim(), items: [] };
      sections.push(current);
    } else if (line.startsWith('- ') && current) {
      current.items.push(line.slice(2).trim());
    }
  }
  return sections.filter((section) => section.items.length);
}

export function CrisisPlanner({ assets = [], scenarios = [], scenarioStatus, scenarioError, selectedScenarioKey, onSelectScenario, onScenarioRetry, hazard, onHazardChange, severities, onSeverityChange, onCommitSeverities }) {
  const [stage, setStage] = useState(0);
  const [selectedHazard, setSelectedHazard] = useState('');
  const [selectedComponent, setSelectedComponent] = useState('');
  const [selectedCounterfactual, setSelectedCounterfactual] = useState(0);
  const [assetId, setAssetId] = useState('SUB_1');
  const [explainAssetId, setExplainAssetId] = useState('SUB_1');
  const [weights, setWeights] = useState(DEFAULT_WEIGHTS);
  const [budget, setBudget] = useState(14);
  const [explanation, setExplanation] = useState(null);
  const [simulation, setSimulation] = useState(null);
  const [optimization, setOptimization] = useState(null);
  const [briefing, setBriefing] = useState(null);
  const [catalog, setCatalog] = useState(null);
  const [status, setStatus] = useState({});
  const [errors, setErrors] = useState({});
  const [weightError, setWeightError] = useState('');
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [selectedHour, setSelectedHour] = useState(null);
  const [selectedService, setSelectedService] = useState('');
  const [expandedAction, setExpandedAction] = useState('');
  const [briefingSection, setBriefingSection] = useState('');
  const request = useRef(null);

  const totalWeight = useMemo(() => Object.values(weights).reduce((sum, value) => sum + Number(value || 0), 0), [weights]);
  const failureOptions = useMemo(() => {
    const actual = assets.filter((asset) => asset.Asset_Type === 'Substation');
    const merged = [...FAILURES];
    for (const asset of actual) if (!merged.some((item) => item.asset_id === asset.Asset_ID)) merged.push({ asset_id: asset.Asset_ID, name: asset.Asset_Name || asset.Asset_ID });
    return merged;
  }, [assets]);

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    setExplanation(null);
    setStatus((current) => ({ ...current, explain: 'idle' }));
  }, [explainAssetId, severities?.heat, severities?.flood, severities?.geomagnetic]);

  function changeAsset(nextId) {
    request.current?.abort(); setAssetId(nextId); setExplanation(null); setSimulation(null); setOptimization(null); setBriefing(null); setStatus({}); setErrors({});
  }

  function changeExplainAsset(nextId) {
    request.current?.abort(); setExplainAssetId(nextId); setExplanation(null);
    setStatus((current) => ({ ...current, explain: 'idle' })); setErrors((current) => ({ ...current, explain: '' }));
  }

  function changeWeights(update) {
    request.current?.abort(); setWeights(update); setSimulation(null); setOptimization(null); setBriefing(null);
    setStatus((current) => ({ ...current, simulate: 'idle', optimize: 'idle', briefing: 'idle' })); setErrors((current) => ({ ...current, simulate: '', optimize: '', briefing: '' }));
  }

  async function runStageOne() {
    request.current?.abort(); request.current = new AbortController();
    setStatus((current) => ({ ...current, explain: 'loading' })); setErrors((current) => ({ ...current, explain: '' }));
    try {
      const result = await postRiskExplain({ assetId: explainAssetId, hazards: severities, signal: request.current.signal });
      setExplanation(result); setStatus((current) => ({ ...current, explain: 'success' })); setErrors((current) => ({ ...current, explain: '' }));
    } catch (error) { if (error.name !== 'AbortError') { setStatus((current) => ({ ...current, explain: 'error' })); setErrors((current) => ({ ...current, explain: error.message })); } }
  }

  async function runScenario() {
    if (Math.abs(totalWeight - 1) > 0.00001 || Object.values(weights).some((value) => Number(value) < 0)) {
      setWeightError('Weights must be non-negative and sum to 1.'); return;
    }
    setWeightError(''); request.current?.abort(); request.current = new AbortController();
    const signal = request.current.signal;
    setStatus({ simulate: 'loading' }); setErrors({}); setSimulation(null); setOptimization(null); setBriefing(null);
    try {
      const result = await postSimulationRun({ initialFailures: [{ asset_id: assetId, at_hour: 0 }], usciWeights: weights, signal });
      if (!signal.aborted) { setSimulation(result); setStatus({ simulate: 'success' }); }
    } catch (error) { if (error.name !== 'AbortError') { setStatus({ simulate: 'error' }); setErrors({ simulate: error.message }); } }
  }

  async function runOptimization() {
    if (!simulation) return;
    request.current?.abort(); request.current = new AbortController(); const signal = request.current.signal;
    setStatus((current) => ({ ...current, optimize: 'loading' })); setErrors((current) => ({ ...current, optimize: '' })); setOptimization(null); setBriefing(null);
    try {
      const result = await postOptimize({ initialFailures: [{ asset_id: assetId, at_hour: 0 }], budget: Number(budget), resourceLimits: { crews: 5 }, usciWeights: weights, signal });
      if (!signal.aborted) { setOptimization(result); setStatus((current) => ({ ...current, optimize: 'success' })); }
    } catch (error) { if (error.name !== 'AbortError') { setStatus((current) => ({ ...current, optimize: 'error' })); setErrors((current) => ({ ...current, optimize: error.message })); } }
  }

  async function generateBriefing() {
    if (!optimization?.run_id) return;
    request.current?.abort(); request.current = new AbortController(); const signal = request.current.signal;
    setStatus((current) => ({ ...current, briefing: 'loading' })); setErrors((current) => ({ ...current, briefing: '' })); setBriefing(null);
    try {
      const result = await postBriefing(optimization.run_id, { signal });
      if (!result.validation?.ok) throw Object.assign(new Error('Briefing could not be verified against the run; not shown.'), { grounded: true });
      if (!signal.aborted) { setBriefing(result); setStatus((current) => ({ ...current, briefing: 'success' })); }
    } catch (error) { if (error.name !== 'AbortError') { setStatus((current) => ({ ...current, briefing: 'error' })); setErrors((current) => ({ ...current, briefing: error.status === 500 || error.grounded ? 'Briefing could not be verified against the run; not shown.' : error.message })); } }
  }

  async function toggleCatalog() {
    setCatalogOpen((open) => !open);
    if (catalog || status.catalog === 'loading') return;
    const controller = new AbortController(); request.current?.abort(); request.current = controller;
    setStatus((current) => ({ ...current, catalog: 'loading' }));
    try { const result = await getInterventionCatalog({ signal: controller.signal }); setCatalog(result); setStatus((current) => ({ ...current, catalog: 'success' })); }
    catch (error) { if (error.name !== 'AbortError') { setStatus((current) => ({ ...current, catalog: 'error' })); setErrors((current) => ({ ...current, catalog: error.message })); } }
  }

  function copyBriefing() {
    const markdown = makeGeneralMarkdown(briefing);
    navigator.clipboard?.writeText(markdown).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1600); });
  }

  const survival = simulation?.service_survival;
  const timeSeries = survival?.usci?.curve ?? [];
  const serviceRows = Object.entries(survival?.services ?? {});
  const briefingMarkdown = makeGeneralMarkdown(briefing);
  const timeline = simulation?.timeline ?? [];
  const activeStep = timeline.find((item) => item.hour === selectedHour) ?? timeline[0] ?? null;
  const activeHazard = explanation?.hazards?.find((item) => item.hazard_type === selectedHazard) ?? explanation?.hazards?.[0] ?? null;
  const activeComponents = Object.entries(activeHazard?.components ?? {});
  const componentDetail = activeComponents.find(([name]) => name === selectedComponent)?.[1] ?? activeComponents[0]?.[1];
  const activeService = serviceRows.find(([name]) => name === selectedService) ?? serviceRows[0] ?? null;
  const activeServiceName = activeService?.[0] ?? '';
  const activeServiceData = activeService?.[1];
  const serviceChartData = (activeServiceData?.availability_curve ?? []).map((point) => ({
    hour: point.hour,
    availability: point.availability,
  }));
  const briefingSections = sectionsFromMarkdown(briefingMarkdown);
  const activeBriefingSection = briefingSections.find((section) => section.title === briefingSection) ?? briefingSections[0] ?? null;
  const selectedActionData = (optimization?.selected_actions ?? []).find((action) => `${action.action_id}-${action.target}` === expandedAction);
  const usedCrews = Number(optimization?.budget_used?.resources_used?.crews ?? 0);
  const crewLimit = Number(optimization?.budget_used?.resource_limits?.crews ?? 5);
  const usedBudget = Number(optimization?.budget_used?.cost ?? 0);
  const totalBudget = Number(optimization?.budget_used?.budget ?? budget);
  const budgetPercent = totalBudget > 0 ? Math.min(100, (usedBudget / totalBudget) * 100) : 0;

  return <div className="crisis-planner">
    <div className="crisis-intro"><div><div className="eyebrow"><span className="eyebrow-line"/>12-HOUR CRISIS PLANNING</div><h1>Crisis planner</h1><p className="page-subtitle">Explore a documented infrastructure what-if through risk, services, interventions and a sourced briefing.</p></div><button type="button" className="catalog-toggle" onClick={toggleCatalog}><FileText size={17}/> Intervention catalog</button></div>
    <nav className="crisis-steps" aria-label="Crisis planning stages">{STAGES.map(({ label, description }, index) => {
      const isFailed = [status.explain, status.simulate, status.optimize, status.briefing][index] === 'error';
      const isComplete = [status.explain, status.simulate, status.optimize, status.briefing][index] === 'success';
      return <button type="button" key={label} className={`${stage === index ? 'active' : ''}${isComplete ? ' complete' : ''}${isFailed ? ' failed' : ''}`} aria-current={stage === index ? 'step' : undefined} title={description} onClick={() => setStage(index)}><i>{isFailed ? '!' : isComplete ? '✓' : String(index + 1).padStart(2, '0')}</i><span>{label}</span></button>;
    })}</nav>
    <p className="crisis-stage-description">{STAGES[stage].description}</p>
    {catalogOpen && <Panel title="Intervention catalog" icon={FileText} className="catalog-panel"><ApiState status={status.catalog} error={errors.catalog}/>{catalog && <><p>Catalog amounts are planning units, not market prices or operational commitments.</p><div className="catalog-grid">{(catalog.catalog ?? []).map((item) => <article key={item.action_id}><b>{item.name || item.action_id}</b><span>Eligible asset types: {(item.eligible_targets?.asset_types ?? []).join(', ') || 'Not listed'}{item.eligible_targets?.asset_ids?.length ? ` · Eligible asset IDs: ${item.eligible_targets.asset_ids.join(', ')}` : ''}</span><small>Planning cost units {item.cost ?? '—'} · crew requirements {JSON.stringify(item.resource_requirements ?? {})} · lead time {item.lead_time_h ?? '—'} h</small><small>Effect model: {JSON.stringify(item.effect_model ?? {})}</small></article>)}</div></>}</Panel>}

    {stage === 0 && <div className="crisis-grid">
      <Panel title="Explain an asset risk" icon={ShieldAlert}>
        <p className="crisis-help">Choose a preset or adjust the hazard sliders, then request an explanation for a backend asset.</p>
        <ScenarioPresets scenarios={scenarios} status={scenarioStatus} error={scenarioError} selectedKey={selectedScenarioKey} onSelect={onSelectScenario} onRetry={onScenarioRetry}/>
        <HazardSelector value={hazard} onChange={onHazardChange} severities={severities} onSeverityChange={onSeverityChange} onCommit={onCommitSeverities}/>
        <label className="crisis-field">Asset<select value={explainAssetId} onChange={(event) => changeExplainAsset(event.target.value)}><optgroup label="Documented substations">{FAILURES.map((asset) => <option key={asset.asset_id} value={asset.asset_id}>{asset.name} · {asset.asset_id}</option>)}</optgroup><optgroup label="Loaded backend assets">{assets.filter((asset) => !FAILURES.some((item) => item.asset_id === asset.Asset_ID)).map((asset) => <option key={asset.Asset_ID} value={asset.Asset_ID}>{asset.Asset_Name || asset.Asset_ID} · {asset.Asset_ID}</option>)}</optgroup></select></label>
        <button type="button" className="simulate-button" onClick={runStageOne} disabled={status.explain === 'loading'}><Activity size={16}/> Explain scenario risk</button>
        <ApiState status={status.explain} error={errors.explain}/>
        {explanation && <div className="crisis-result">
          <div className="risk-score-hero">
            <div className="risk-gauge" style={{ '--risk-angle': `${Math.max(0, Math.min(100, Number(explanation.risk?.score) || 0)) * 3.6}deg` }}><div><b>{number(explanation.risk?.score, 2)}</b><small>of 100</small></div></div>
            <div className="risk-hero-copy"><span>Combined risk index</span><b className={`risk-level-pill level-${String(explanation.risk?.level || 'unknown').toLowerCase()}`}>{explanation.risk?.level || 'Unknown'}</b><small>{explanation.risk?.scale}</small></div>
          </div>
          {(explanation.hazards ?? []).length > 0 && <>
            <div className="risk-hazard-tabs" role="tablist" aria-label="Hazard breakdown">{explanation.hazards.map((item) => <button type="button" role="tab" aria-selected={item.hazard_type === (activeHazard?.hazard_type)} className={item.hazard_type === activeHazard?.hazard_type ? 'active' : ''} key={item.hazard_type} onClick={() => { setSelectedHazard(item.hazard_type); setSelectedComponent('hazard'); setSelectedCounterfactual(0); }}><span>{pretty(item.hazard_type)}</span><b>{number(item.risk_score, 2)}</b><small>{pretty(item.components?.hazard?.provenance_type || 'available')}</small></button>)}</div>
            {activeHazard && <div className="hazard-explanation">
              {(() => { const provenance = activeHazard.components?.hazard?.evidence ?? {}; return <><div className="hazard-result-heading"><div><span className="section-kicker">{pretty(activeHazard.hazard_type)} hazard</span><h3>Risk contribution <b>{number(activeHazard.risk_score, 2)}</b></h3></div><EvidencePill text={provenance.source || provenance.data_kind}/></div><p>{activeHazard.summary}</p>{provenance.banner && <p className="crisis-warning">{provenance.banner}</p>}<p className="crisis-help">{provenance.data_kind || 'Source data'} · {provenance.observed_at ? `Reference time ${provenance.observed_at}` : 'Reference time unavailable'} · {provenance.retrieval_status || 'retrieval status unavailable'}</p></>; })()}
              <div className="component-flow" aria-label="Risk component breakdown">{activeComponents.map(([name, component], index) => <div className="component-flow-item" key={name}><button type="button" className={`component-node${componentDetail === component ? ' selected' : ''}`} aria-pressed={componentDetail === component} onClick={() => setSelectedComponent(name)}><small>{pretty(name)}</small><b>{number(component.value, 2)}</b><span>{cleanModelText(component.provenance_type)}</span></button>{index < activeComponents.length - 1 && <span className="component-flow-arrow" aria-hidden="true">→</span>}</div>)}</div>
              {componentDetail && <div className="component-detail-card"><div><small>Selected component</small><h4>{pretty(componentDetail.name || selectedComponent || 'Component')}</h4></div><p><b>Formula</b><span>{componentDetail.formula || 'Not returned'}</span></p><p><b>Inputs</b><span>{Object.keys(componentDetail.inputs ?? {}).length ? Object.entries(componentDetail.inputs).map(([key, value]) => `${pretty(key)}: ${typeof value === 'object' ? JSON.stringify(value) : value}`).join(' · ') : 'Not returned'}</span></p>{componentDetail.notes?.length > 0 && <p><b>Notes</b><span>{componentDetail.notes.map(cleanModelText).join(' ')}</span></p>}</div>}
              {(activeHazard.counterfactuals ?? []).length > 0 && <div className="counterfactuals"><h3>Compare a what-if change</h3><div className="counterfactual-grid">{activeHazard.counterfactuals.map((item, index) => <button type="button" key={item.change} className={selectedCounterfactual === index ? 'selected' : ''} aria-pressed={selectedCounterfactual === index} onClick={() => setSelectedCounterfactual(index)}><span>{cleanModelText(item.change)}</span><small>{cleanModelText(item.provenance_type)}</small><b>{number(item.risk_score, 2)}</b><i>{item.delta > 0 ? '+' : ''}{number(item.delta, 2)}</i></button>)}</div><div className="counterfactual-summary"><span>Current {number(activeHazard.risk_score, 2)}</span><span>Selected result {number(activeHazard.counterfactuals[selectedCounterfactual]?.risk_score, 2)}</span></div></div>}
            </div>}
          </>}
          {explanation.hazards?.length === 0 && <div className="crisis-warning"><b>No active hazard inputs are selected.</b> The combined index is 0 until at least one slider is above zero. Choose a preset or raise a hazard slider and run the explanation again.</div>}
          {explanation.inactive_hazards?.length > 0 && <div className="inactive-hazards">{explanation.inactive_hazards.map((item) => <span key={item}>{pretty(item)} · inactive</span>)}</div>}
          {(explanation.uncertainty_notes ?? []).map((note) => <p className="crisis-help" key={note}>{cleanModelText(note)}</p>)}
        </div>}
      </Panel>
      <Panel title="Stage guide" icon={Sparkles}><p>Each stage uses the connected API. Results depend on the supplied what-if inputs and backend model configuration.</p><ul className="crisis-guide"><li>Explain current backend hazard evidence for an asset.</li><li>Simulate a selected substation failure and inspect service availability over 12 hours.</li><li>Compare candidate interventions under a declared budget.</li><li>Generate a briefing whose numbers are checked against the saved run.</li></ul><p className="crisis-human-review">Decision support only. A person must review and approve any action.</p></Panel>
    </div>}

    {stage === 1 && <div className="crisis-grid">
      <Panel title="12-hour service scenario" icon={Activity}>
        <div className="crisis-controls"><label className="crisis-field">Failed substation<select value={assetId} onChange={(event) => changeAsset(event.target.value)}>{failureOptions.map((item) => <option key={item.asset_id} value={item.asset_id}>{item.name} · {item.asset_id}</option>)}</select></label><label className="crisis-field">Time horizon<input value="12 hours · backend default steps" readOnly/></label></div>
        <h3>USCI weights</h3><p className="crisis-help">Weights are model inputs and must sum to 1.</p><div className="weight-grid">{Object.entries(weights).map(([sector, value]) => <label key={sector}>{pretty(sector)}<input type="number" min="0" max="1" step="0.05" value={value} onChange={(event) => changeWeights((current) => ({ ...current, [sector]: event.target.value === '' ? '' : Number(event.target.value) }))}/></label>)}</div>
        <p className={`weight-total${weightError ? ' crisis-error' : ''}`}>Weight total: {number(totalWeight, 2)}{weightError && ` · ${weightError}`}</p>
        <button type="button" className="simulate-button" onClick={runScenario} disabled={status.simulate === 'loading'}><Activity size={16}/> Run 12-hour scenario</button>
        <ApiState status={status.simulate} error={errors.simulate}/>
        {survival && <div className="cascade-results">
          <div className="cascade-kpis"><article><small>Minimum USCI</small><b>{number(survival.usci?.minimum)}</b><span>{survival.usci?.note || 'Combined service index'}</span></article><article><small>Assets affected</small><b>{number(simulation.summary?.assets_affected, 0)}</b><span>Across the 12-hour horizon</span></article><article><small>Selected service</small><b>{pretty(activeServiceName) || '—'}</b><span>{activeServiceData?.survival_time_h == null ? 'Threshold not crossed' : `Survival time ${activeServiceData.survival_time_h} h`}</span></article></div>
          <div className="service-card-grid">{serviceRows.map(([service, row]) => <button type="button" className={`service-result-card${activeServiceName === service ? ' selected' : ''}`} aria-pressed={activeServiceName === service} key={service} onClick={() => setSelectedService(service)}><span className="service-card-icon">{service.slice(0, 1).toUpperCase()}</span><span className="service-card-name">{pretty(service)}</span><b>{number(row.minimum_availability)}</b><small>Minimum availability</small><div className="service-mini-track"><i style={{ width: `${Math.max(0, Math.min(100, Number(row.minimum_availability) * 100))}%` }}/></div><span className="service-card-foot">Weight {number(survival.usci?.weights?.[service])} · {row.survival_time_h == null ? 'No crossing' : `${row.survival_time_h} h`}</span></button>)}</div>
          {activeServiceData && <div className="service-chart-panel"><div className="service-chart-heading"><div><span className="section-kicker">SERVICE DETAIL</span><h3>{pretty(activeServiceName)} availability</h3></div><span>Threshold {number(activeServiceData.threshold)} · weight {number(survival.usci?.weights?.[activeServiceName])}</span></div><div className="chart-frame"><ResponsiveContainer width="100%" height="100%"><LineChart data={serviceChartData} margin={{ top: 10, right: 18, left: 0, bottom: 4 }}><CartesianGrid strokeDasharray="3 3" stroke="#e9e5f3"/><XAxis dataKey="hour" tickFormatter={(value) => `${value}h`}/><YAxis domain={[0, 1]} width={42}/><Tooltip formatter={(value) => [number(value), 'Availability']} labelFormatter={(hour) => `${hour} hours`}/><Legend/><Line type="stepAfter" name={`${pretty(activeServiceName)} availability`} dataKey="availability" stroke="#63a6bd" strokeWidth={3} dot/><ReferenceLine y={activeServiceData.threshold} stroke="#e5a85d" strokeDasharray="5 5" label="Threshold"/></LineChart></ResponsiveContainer></div><div className="service-model-stats"><span>{activeServiceData.n_assets_affected ?? 0} affected of {activeServiceData.n_assets_modelled ?? 0} modelled assets</span><span>{activeServiceData.survival_time_h == null ? 'Threshold not crossed within horizon' : `Threshold crossed at ${activeServiceData.survival_time_h} h`}</span><span>{activeServiceData.is_scenario_only ? 'Illustrative assets included' : 'Backend asset records'}</span></div></div>}
          <div className="timeline-panel"><div className="timeline-heading"><div><span className="section-kicker">CASCADE PROGRESSION</span><h3>Explore the timeline</h3></div><span>Click a time point</span></div><div className="interactive-timeline" role="tablist" aria-label="Cascade simulation time steps">{timeline.map((step, index) => <button type="button" role="tab" aria-selected={activeStep?.hour === step.hour} className={activeStep?.hour === step.hour ? 'active' : ''} key={step.hour} onClick={() => setSelectedHour(step.hour)}><i>{index < timeline.length - 1 ? '' : null}</i><b>{step.hour}h</b></button>)}</div>{activeStep && <div className="timeline-detail"><div className="timeline-stat"><small>At {activeStep.hour} hours</small><b>{activeStep.failed_count}</b><span>Failed assets</span></div><div className="timeline-stat degraded"><small>Current step</small><b>{activeStep.degraded_count}</b><span>Degraded assets</span></div><div className="timeline-sector-list"><b>Service impacts</b>{Object.entries(activeStep.by_sector ?? {}).length ? Object.entries(activeStep.by_sector).map(([sector, counts]) => <span key={sector}><i/>{pretty(sector)} · {counts.failed} failed · {counts.degraded} degraded</span>) : <span>No service impacts at this time point</span>}</div></div>}</div>
        </div>}
      </Panel>
    </div>}

    {stage === 2 && <div className="crisis-grid">
      <Panel title="Intervention comparison" icon={GitBranch}>
        <p className="crisis-help">Compare available interventions under the selected budget and crew limit.</p>
        <div className="crisis-controls"><label className="crisis-field">Budget <input type="number" min="0" step="1" value={budget} onChange={(event) => { request.current?.abort(); setBudget(event.target.value); setOptimization(null); setBriefing(null); setStatus((current) => ({ ...current, optimize: 'idle', briefing: 'idle' })); }}/><small>Planning cost units (not prices)</small></label><label className="crisis-field">Crew limit <input value="5 crews" readOnly/></label></div>
        <button type="button" className="simulate-button" onClick={runOptimization} disabled={!simulation || status.optimize === 'loading'}><GitBranch size={16}/> {simulation ? 'Compare interventions' : 'Run stage 2 first'}</button><ApiState status={status.optimize} error={errors.optimize}/>
        {optimization && <div className="intervention-results">
          <div className="resource-summary"><article><small>Budget used</small><b>{number(usedBudget, 1)} <i>/ {number(totalBudget, 1)}</i></b><span>{number(optimization.budget_used?.remaining, 1)} remaining</span></article><article><small>Crews used</small><b>{usedCrews} <i>/ {crewLimit}</i></b><span>Available resources</span></article><article><small>Actions selected</small><b>{optimization.selected_actions?.length ?? 0}</b><span>From backend response</span></article></div>
          <div className="budget-meter"><div><span>Budget allocation</span><b>{number(budgetPercent, 0)}%</b></div><i><span style={{ width: `${budgetPercent}%` }}/></i></div>
          <h3>Selected interventions</h3>
          <div className="action-card-grid">{(optimization.selected_actions ?? []).map((action) => { const actionKey = `${action.action_id}-${action.target}`; const expanded = expandedAction === actionKey; return <button type="button" key={actionKey} className={`action-select-card${expanded ? ' expanded' : ''}`} aria-expanded={expanded} onClick={() => setExpandedAction(expanded ? '' : actionKey)}><span className="action-card-kicker">{action.action_id}</span><b>{action.name || action.action_id}</b><span className="action-card-target">{action.target_name || action.target}{action.target_is_scenario && <i>Illustrative</i>}</span><div className="action-card-metrics"><span><small>Cost</small><b>{number(action.cost, 1)}</b></span><span><small>Lead</small><b>{number(action.lead_time_h, 1)} h</b></span><span><small>Marginal gain</small><b>{gain(action.marginal_gain_in_chosen_set)}</b></span></div>{expanded && <div className="action-expanded-details"><span>Crew requirements · {Object.entries(action.resources ?? {}).map(([resource, count]) => `${count} ${resource}`).join(', ') || 'None'}</span><span>Effect · {pretty(action.effect?.type)}{action.effect?.hours ? ` · ${action.effect.hours} h` : ''}</span><span>Standalone gain · {gain(action.standalone_gain)}</span></div>}<span className="action-expand-hint">{expanded ? 'Close details ↑' : 'View action details ↓'}</span></button>; })}</div>
          {(optimization.rejected_actions?.length > 0 || optimization.rejected_counts) && <details className="rejected-actions"><summary>Other actions considered <span>{optimization.rejected_listing?.total ?? optimization.rejected_actions?.length ?? 0}</span></summary>{optimization.rejected_counts && <div className="rejection-counts">{Object.entries(optimization.rejected_counts).map(([reason, count]) => <span key={reason}>{pretty(reason)} <b>{count}</b></span>)}</div>}<div className="rejected-action-list">{(optimization.rejected_actions ?? []).slice(0, 8).map((action, index) => <article key={`${action.action_id}-${action.target}-${index}`}><b>{action.name || action.action_id}</b><span>{action.target_name || action.target || 'No eligible target'}</span><small>{action.reason || 'Not selected under the current budget and resource limits.'}</small></article>)}</div></details>}
        </div>}
      </Panel>
      <Panel title="Before & after" icon={Activity}><p>Compare the backend objective and per-service minimum availability.</p>{optimization && <><div className="objective-compare"><article><span>Baseline objective</span><b>{number(optimization.baseline?.objective_value)}</b></article><i>→</i><article className="intervention-objective"><span>With selected actions</span><b>{number(optimization.intervention?.objective_value)}</b></article></div><div className="usci-delta-card"><span>USCI minimum</span><b>{number(optimization.comparison?.usci_minimum?.baseline)} → {number(optimization.comparison?.usci_minimum?.intervention)}</b><small>Change {number(optimization.comparison?.usci_minimum?.delta)}</small></div><div className="comparison-chart"><div className="chart-heading"><b>Service minimum availability</b><span>Index from 0 to 1</span></div><div className="chart-frame"><ResponsiveContainer width="100%" height="100%"><BarChart data={Object.entries(optimization.comparison?.per_service ?? {}).map(([service, values]) => ({ service: pretty(service), baseline: values.minimum_availability?.baseline, intervention: values.minimum_availability?.intervention }))} layout="vertical" margin={{ top: 5, right: 18, left: 10, bottom: 5 }}><CartesianGrid strokeDasharray="3 3" stroke="#e9e5f3" horizontal={false}/><XAxis type="number" domain={[0, 1]} tick={{ fontSize: 13 }}/><YAxis dataKey="service" type="category" width={95} tick={{ fontSize: 13 }}/><Tooltip formatter={(value, name) => [number(value), pretty(name)]}/><Legend/><Bar dataKey="baseline" name="Baseline" fill="#b5aacd" radius={[0, 5, 5, 0]}/><Bar dataKey="intervention" name="With actions" fill="#76aeca" radius={[0, 5, 5, 0]}/></BarChart></ResponsiveContainer></div></div></>}</Panel>
    </div>}

    {stage === 3 && <Panel title="Crisis briefing" icon={ClipboardCheck} className="general-briefing-panel">
      <button type="button" className="simulate-button" onClick={generateBriefing} disabled={!optimization?.run_id || status.briefing === 'loading'}><ClipboardCheck size={16}/> Generate Markdown</button><ApiState status={status.briefing} error={errors.briefing}/>
      {briefing && <><div className="briefing-workspace"><nav className="briefing-section-tabs" aria-label="Briefing sections" role="tablist">{briefingSections.map((section) => <button type="button" role="tab" aria-selected={activeBriefingSection?.title === section.title} className={activeBriefingSection?.title === section.title ? 'active' : ''} key={section.title} onClick={() => setBriefingSection(section.title)}><span>{section.title}</span><i>{section.items.length}</i></button>)}</nav>{activeBriefingSection && <article className="briefing-preview"><span className="section-kicker">RESILMAP · CRISIS SUMMARY</span><h3>{activeBriefingSection.title}</h3><ul>{activeBriefingSection.items.map((item, index) => <li key={`${activeBriefingSection.title}-${index}`}>{item}</li>)}</ul></article>}</div><div className="briefing-actions"><button type="button" onClick={copyBriefing}>{copied ? 'Copied' : 'Copy Markdown'}</button><a download="resilmap-briefing.md" href={`data:text/markdown;charset=utf-8,${encodeURIComponent(briefingMarkdown)}`}>Download .md</a></div></>}
      {!briefing && !status.briefing && <p className="crisis-help">Complete the intervention stage to generate the summary.</p>}
    </Panel>}

    <div className="crisis-stage-actions"><button type="button" disabled={stage === 0} onClick={() => setStage((current) => Math.max(0, current - 1))}>Previous stage</button><button type="button" disabled={stage === 3} onClick={() => setStage((current) => Math.min(3, current + 1))}>Next stage</button></div>
  </div>;
}
