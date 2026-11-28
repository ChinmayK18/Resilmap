const DEFAULT_API_URL = 'http://localhost:8000';

export const API_BASE_URL = (import.meta.env.VITE_API_URL || DEFAULT_API_URL).replace(/\/+$/, '');

export class ApiError extends Error {
  constructor(message, { status = null, cause = undefined } = {}) {
    super(message, { cause });
    this.name = 'ApiError';
    this.status = status;
  }
}

async function requestJson(path, { method = 'GET', body, signal, headers: extraHeaders = {}, credentials = 'include' } = {}) {
  let response;

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: {
        Accept: 'application/json',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...extraHeaders,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials,
      signal,
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError(`Could not connect to the ResilMap API at ${API_BASE_URL}.`, { cause: error });
  }

  let text;
  try {
    text = await response.text();
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError(`Could not read the API response (HTTP ${response.status}).`, {
      status: response.status,
      cause: error,
    });
  }

  let data;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (error) {
    if (!response.ok) {
      throw new ApiError(`API request failed (HTTP ${response.status}): ${text || response.statusText}`, {
        status: response.status,
        cause: error,
      });
    }
    throw new ApiError(`The API returned invalid JSON (HTTP ${response.status}).`, {
      status: response.status,
      cause: error,
    });
  }

  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string'
      ? detail
      : detail == null
        ? `API request failed (HTTP ${response.status}).`
        : JSON.stringify(detail);
    throw new ApiError(message, { status: response.status });
  }

  if (data === null || typeof data !== 'object') {
    throw new ApiError(`The API returned an unexpected JSON response (HTTP ${response.status}).`, {
      status: response.status,
    });
  }

  return data;
}

export function authMe({ signal } = {}) { return requestJson('/auth/me', { signal }); }
export function authRegister(payload) { return requestJson('/auth/register', { method: 'POST', body: payload }); }
export function authLogin(payload) { return requestJson('/auth/login', { method: 'POST', body: payload }); }
export function authLogout(token) {
  return requestJson('/auth/logout', { method: 'POST', headers: { 'X-CSRF-Token': token } });
}
export function authForgotPassword(email) { return requestJson('/auth/forgot-password', { method: 'POST', body: { email } }); }
export function authResetPassword(token, password) { return requestJson('/auth/reset-password', { method: 'POST', body: { token, password } }); }
export function authGoogleUrl() { return `${API_BASE_URL}/auth/google`; }

export function getHealth({ signal } = {}) {
  return requestJson('/health', { signal });
}

export function getAssets({ assetType, signal } = {}) {
  const query = new URLSearchParams();
  if (assetType) query.set('asset_type', assetType);
  const encodedQuery = query.toString();
  const suffix = encodedQuery ? `?${encodedQuery}` : '';
  return requestJson(`/api/assets${suffix}`, { signal });
}

export function getHazardScenarios({ signal } = {}) {
  return requestJson('/api/hazards/scenarios', { signal });
}

export function getMlAnomalies({ top = 50, signal } = {}) {
  const query = new URLSearchParams({ top: String(top) });
  return requestJson(`/api/ml/anomalies?${query.toString()}`, { signal });
}

export function getMlRisk({ top = 50, hazardType, assetType, signal } = {}) {
  const query = new URLSearchParams({ top: String(top) });
  if (hazardType) query.set('hazard_type', hazardType);
  if (assetType) query.set('asset_type', assetType);
  return requestJson(`/api/ml/risk?${query.toString()}`, { signal });
}

export function getMlEvents({ top = 50, hazardType, signal } = {}) {
  const query = new URLSearchParams({ top: String(top) });
  if (hazardType) query.set('hazard_type', hazardType);
  return requestJson(`/api/ml/events?${query.toString()}`, { signal });
}

export function getLiveWeatherHazardScore({ signal } = {}) {
  return requestJson('/api/live-weather/hazard-score', { signal });
}

export function getCascadeSubstations({ signal } = {}) {
  return requestJson('/api/cascade/substations', { signal });
}

export function postCascadeRun({ failedSubstation, hazardType, eventDate, top = 50, signal } = {}) {
  const body = {
    failed_substation: failedSubstation,
    hazard_type: hazardType,
    event_date: eventDate,
    top,
  };
  return requestJson('/api/cascade/run', { method: 'POST', body, signal });
}

export function postRisk(hazards, { assetType = null, signal } = {}) {
  return requestJson('/api/risk', {
    method: 'POST',
    body: { hazards, asset_type: assetType },
    signal,
  });
}

export function postRiskExplain({ assetId, useCurrentHazards = true, hazards, signal } = {}) {
  return requestJson('/api/risk/explain', { method: 'POST', signal, body: {
    asset_id: assetId,
    ...(hazards ? { hazards } : { use_current_hazards: useCurrentHazards }),
  } });
}

export function getDependencies({ evidenceStatus, sector, includeScenario = true, signal } = {}) {
  const query = new URLSearchParams({ include_scenario: String(includeScenario), connected_only: 'true' });
  if (evidenceStatus) query.set('evidence_status', evidenceStatus);
  if (sector) query.set('sector', sector);
  return requestJson(`/api/dependencies?${query}`, { signal });
}

export function getAssetProfile(assetId, { signal } = {}) {
  return requestJson(`/api/assets/${encodeURIComponent(assetId)}`, { signal });
}

export function getInterventionCatalog({ signal } = {}) {
  return requestJson('/api/interventions/catalog', { signal });
}

export function postSimulationRun({ initialFailures, usciWeights, defaultThreshold = 0.5, serviceThresholds, signal } = {}) {
  return requestJson('/api/simulations/run', { method: 'POST', signal, body: {
    initial_failures: initialFailures, usci_weights: usciWeights, default_threshold: defaultThreshold,
    ...(serviceThresholds ? { service_thresholds: serviceThresholds } : {}), save: true,
  } });
}

export function postOptimize({ initialFailures, budget = 14, resourceLimits = { crews: 5 }, usciWeights, signal } = {}) {
  return requestJson('/api/interventions/optimize', { method: 'POST', signal, body: {
    initial_failures: initialFailures, budget, resource_limits: resourceLimits, usci_weights: usciWeights, save: true,
  } });
}

export function postBriefing(runId, { signal } = {}) {
  return requestJson('/api/briefings/generate', { method: 'POST', signal, body: { run_id: runId } });
}

export function getSavedRun(runId, { signal } = {}) {
  return requestJson(`/api/simulations/${encodeURIComponent(runId)}`, { signal });
}
