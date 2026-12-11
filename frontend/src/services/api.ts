import type {
  AlertRecord,
  AnalysisResponse,
  AuditEvent,
  BackendAuditStatus,
  ChartData,
  HealthResponse,
  KPIs,
  SessionComparison,
  SessionSummary,
  SessionsResponse,
} from '../types'

const API_BASE = '/api'

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Erreur serveur (${res.status})`
    try {
      const err = await res.json()
      if (err?.detail) message = err.detail
    } catch {
      // ignore non-json response
    }
    throw new Error(message)
  }
  return res.json() as Promise<T>
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/health`)
  return handleResponse<HealthResponse>(res)
}

export async function analyzeCsvFile(
  file: File,
  page = 1,
  pageSize = 25,
  columnMapping?: Record<string, string>,
): Promise<AnalysisResponse> {
  const formData = new FormData()
  formData.append('file', file)
  if (columnMapping) {
    formData.append('column_mapping', JSON.stringify(columnMapping))
  }
  const res = await fetch(
    `${API_BASE}/analyze-csv?page=${page}&page_size=${pageSize}`,
    {
      method: 'POST',
      body: formData,
    },
  )
  return handleResponse<AnalysisResponse>(res)
}

export async function analyzeSampleLedger(
  page = 1,
  pageSize = 25,
): Promise<AnalysisResponse> {
  const res = await fetch(
    `${API_BASE}/analyze-demo?page=${page}&page_size=${pageSize}`,
    {
      method: 'POST',
    },
  )
  return handleResponse<AnalysisResponse>(res)
}

export interface AlertFilterParams {
  page?: number
  pageSize?: number
  criticite?: string
  statut?: string
  fournisseur?: string
  search?: string
  sortBy?: string
  sortDir?: 'asc' | 'desc'
}

export async function fetchAlerts(
  params: AlertFilterParams = {},
): Promise<AnalysisResponse> {
  const sp = new URLSearchParams()
  if (params.page) sp.set('page', String(params.page))
  if (params.pageSize) sp.set('page_size', String(params.pageSize))
  if (params.criticite && params.criticite !== 'Tous') {
    sp.set('criticite', params.criticite)
  }
  if (params.statut && params.statut !== 'Tous') {
    sp.set('statut', params.statut)
  }
  if (params.fournisseur) sp.set('fournisseur', params.fournisseur)
  if (params.search) sp.set('search', params.search)
  if (params.sortBy) sp.set('sort_by', params.sortBy)
  if (params.sortDir) sp.set('sort_dir', params.sortDir)

  const res = await fetch(`${API_BASE}/alerts?${sp.toString()}`)
  return handleResponse<AnalysisResponse>(res)
}

export async function updateAlertStatus(
  alertId: string,
  payload: {
    statut: BackendAuditStatus
    motif_fp?: string | null
    commentaire?: string
  },
): Promise<{
  updated: AlertRecord
  updated_count: number
  kpis: KPIs
  charts: ChartData
}> {
  const res = await fetch(
    `${API_BASE}/alerts/${encodeURIComponent(alertId)}/status`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return handleResponse(res)
}

export async function fetchSessions(): Promise<SessionsResponse> {
  const res = await fetch(`${API_BASE}/sessions`)
  return handleResponse<SessionsResponse>(res)
}

export async function activateSession(
  sessionId: number,
  page = 1,
  pageSize = 25,
): Promise<AnalysisResponse> {
  const res = await fetch(
    `${API_BASE}/sessions/${sessionId}/activate?page=${page}&page_size=${pageSize}`,
    { method: 'POST' },
  )
  return handleResponse<AnalysisResponse>(res)
}

export async function deleteSession(sessionId: number): Promise<{
  deleted_session_id: number
  active_session_id: number | null
  sessions: SessionSummary[]
}> {
  const res = await fetch(`${API_BASE}/sessions/${sessionId}`, {
    method: 'DELETE',
  })
  return handleResponse(res)
}

export async function compareSessions(
  baseId: number,
  targetId?: number,
): Promise<SessionComparison> {
  const sp = new URLSearchParams({ base_id: String(baseId) })
  if (targetId !== undefined) sp.set('target_id', String(targetId))
  const res = await fetch(`${API_BASE}/sessions/compare?${sp.toString()}`)
  return handleResponse<SessionComparison>(res)
}

export async function fetchAuditTrail(
  alertId?: string,
  limit = 30,
): Promise<{ events: AuditEvent[] }> {
  const sp = new URLSearchParams({ limit: String(limit) })
  if (alertId) sp.set('alert_id', alertId)
  const res = await fetch(`${API_BASE}/audit-trail?${sp.toString()}`)
  return handleResponse<{ events: AuditEvent[] }>(res)
}

export async function bulkUpdateAlertStatus(payload: {
  alert_ids: string[]
  statut: BackendAuditStatus
  motif_fp?: string | null
  commentaire?: string
}): Promise<{
  updated_count: number
  updated_ids: string[]
  kpis: KPIs
  charts: ChartData
}> {
  const res = await fetch(`${API_BASE}/alerts/bulk-status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse(res)
}

export function getExportReportUrl(onlyQualified = false): string {
  return onlyQualified
    ? `${API_BASE}/export-report?only_qualified=true`
    : `${API_BASE}/export-report`
}

export function getExportXlsxUrl(onlyQualified = false): string {
  return onlyQualified
    ? `${API_BASE}/export-xlsx?only_qualified=true`
    : `${API_BASE}/export-xlsx`
}
