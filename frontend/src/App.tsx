import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronDown, Download, FileSpreadsheet, Printer, Settings, Trash2, Upload } from 'lucide-react'
import { ImportModal } from './components/ImportModal'
import { SettingsModal } from './components/SettingsModal'
import { EntriesControlPage } from './pages/EntriesControlPage'
import { SynthesisCircuitPage } from './pages/SynthesisCircuitPage'
import {
  activateSession,
  analyzeCsvFile,
  analyzeSampleLedger,
  bulkUpdateAlertStatus,
  deleteSession,
  fetchAlerts,
  fetchHealth,
  fetchSessions,
  getExportReportUrl,
  getExportXlsxUrl,
  updateAlertStatus,
} from './services/api'
import { hasExactStandardSchema, inspectCsvFile } from './utils/csvMapping'
import { formatInteger } from './utils/format'
import type {
  AnalysisResponse,
  BackendAuditStatus,
  SessionSummary,
} from './types'

type ActiveTab = 'entries' | 'synthesis'

interface FilterState {
  page: number
  pageSize: number
  criticite: string
  statut: string
  fournisseur: string
  search: string
  sortBy: string
  sortDir: 'asc' | 'desc'
}

const DEFAULT_FILTERS: FilterState = {
  page: 1,
  pageSize: 25,
  criticite: 'Tous',
  statut: 'Tous',
  fournisseur: '',
  search: '',
  sortBy: 'score_risque',
  sortDir: 'desc',
}

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('entries')
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null)
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [sessionMenuOpen, setSessionMenuOpen] = useState(false)
  const [exportMenuOpen, setExportMenuOpen] = useState(false)
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
  const [ingesting, setIngesting] = useState(false)
  const [tableLoading, setTableLoading] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [pendingExternalFile, setPendingExternalFile] = useState<File | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const sessionMenuRef = useRef<HTMLDivElement | null>(null)
  const exportMenuRef = useRef<HTMLDivElement | null>(null)

  const refreshSessions = useCallback(async () => {
    try {
      const res = await fetchSessions()
      setSessions(res.sessions ?? [])
    } catch {
      // ignore non-critical session list errors
    }
  }, [])

  useEffect(() => {
    void (async () => {
      try {
        const h = await fetchHealth()
        if (h.active_session_rows > 0) {
          const existing = await fetchAlerts({ page: 1, pageSize: 25 })
          setAnalysis(existing)
        }
        await refreshSessions()
      } catch (err) {
        setError(
          err instanceof Error ? err.message : 'Service de contrôle indisponible.',
        )
      }
    })()
  }, [refreshSessions])

  useEffect(() => {
    if (!sessionMenuOpen && !exportMenuOpen) return
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (sessionMenuRef.current && !sessionMenuRef.current.contains(target)) {
        setSessionMenuOpen(false)
      }
      if (exportMenuRef.current && !exportMenuRef.current.contains(target)) {
        setExportMenuOpen(false)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSessionMenuOpen(false)
        setExportMenuOpen(false)
      }
    }
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [sessionMenuOpen, exportMenuOpen])

  const reloadAlerts = useCallback(async (next: FilterState) => {
    setTableLoading(true)
    try {
      const res = await fetchAlerts({
        page: next.page,
        pageSize: next.pageSize,
        criticite: next.criticite,
        statut: next.statut,
        fournisseur: next.fournisseur,
        search: next.search,
        sortBy: next.sortBy,
        sortDir: next.sortDir,
      })
      setAnalysis(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Erreur de chargement.')
    } finally {
      setTableLoading(false)
    }
  }, [])

  const handleUploadFile = async (
    file: File,
    columnMapping?: Record<string, string>,
  ) => {
    setIngesting(true)
    setError(null)
    try {
      const res = await analyzeCsvFile(file, 1, 25, columnMapping)
      setAnalysis(res)
      setFilters(DEFAULT_FILTERS)
      setPendingExternalFile(null)
      setImportOpen(false)
      void refreshSessions()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur d'import CSV.")
    } finally {
      setIngesting(false)
    }
  }

  const handleEmptyDropSelect = async (file: File) => {
    setError(null)
    const info = await inspectCsvFile(file)
    if (info.headers.length > 0 && hasExactStandardSchema(info.headers)) {
      await handleUploadFile(file)
    } else {
      setPendingExternalFile(file)
      setImportOpen(true)
    }
  }

  const handleUseSample = async () => {
    setIngesting(true)
    setError(null)
    try {
      const res = await analyzeSampleLedger(1, 25)
      setAnalysis(res)
      setFilters(DEFAULT_FILTERS)
      setImportOpen(false)
      void refreshSessions()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Erreur de chargement.')
    } finally {
      setIngesting(false)
    }
  }

  const handleActivateSession = async (sessionId: number) => {
    setSessionMenuOpen(false)
    if (sessionId === analysis?.session_id) return
    setTableLoading(true)
    setError(null)
    try {
      const res = await activateSession(sessionId, 1, filters.pageSize)
      setAnalysis(res)
      setFilters({ ...DEFAULT_FILTERS, pageSize: filters.pageSize })
      void refreshSessions()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossible de changer de session.')
    } finally {
      setTableLoading(false)
    }
  }

  const handleDeleteSession = async (sessionId: number, e: React.MouseEvent) => {
    e.stopPropagation()
    setError(null)
    try {
      const wasActive = sessionId === analysis?.session_id
      const res = await deleteSession(sessionId)
      setSessions(res.sessions)
      if (wasActive) {
        if (res.active_session_id !== null) {
          const next = await fetchAlerts({ page: 1, pageSize: filters.pageSize })
          setAnalysis(next)
          setFilters({ ...DEFAULT_FILTERS, pageSize: filters.pageSize })
        } else {
          setAnalysis(null)
          setSessionMenuOpen(false)
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Suppression impossible.')
    }
  }

  const handlePrintSynthesis = () => {
    setExportMenuOpen(false)
    setActiveTab('synthesis')
    window.setTimeout(() => window.print(), 180)
  }

  const handleSelectVendor = (vendor: string) => {
    const next: FilterState = { ...DEFAULT_FILTERS, fournisseur: vendor }
    setFilters(next)
    setActiveTab('entries')
    if (analysis) {
      void reloadAlerts(next)
    }
  }

  const handleFilterChange = (patch: Partial<FilterState>) => {
    const next = { ...filters, ...patch }
    setFilters(next)
    if (analysis) {
      void reloadAlerts(next)
    }
  }

  const handleSaveStatus = async (
    alertId: string,
    payload: {
      statut: BackendAuditStatus
      motif_fp?: string | null
      commentaire?: string
    },
  ) => {
    const res = await updateAlertStatus(alertId, payload)
    setAnalysis((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        kpis: res.kpis,
        charts: res.charts,
        alerts: {
          ...prev.alerts,
          items: prev.alerts.items.map((item) =>
            item.alert_id === res.updated.alert_id ? res.updated : item,
          ),
        },
      }
    })
    void refreshSessions()
  }

  const handleBulkSaveStatus = async (
    alertIds: string[],
    payload: {
      statut: BackendAuditStatus
      motif_fp?: string | null
      commentaire?: string
    },
  ) => {
    await bulkUpdateAlertStatus({ alert_ids: alertIds, ...payload })
    await reloadAlerts(filters)
    void refreshSessions()
  }

  const hasData = Boolean(analysis && analysis.kpis?.total_ecritures)

  return (
    <div className="min-h-screen bg-[#FAFAFA] text-zinc-950">
      {/* Single 56px fixed top navigation */}
      <header className="sticky top-0 z-30 h-14 border-b border-zinc-200 bg-white print:hidden">
        <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between gap-4 px-6">
          <div className="flex h-full items-center gap-8">
            <span className="text-sm font-semibold tracking-tight text-zinc-950">
              AuditLedger
            </span>

            <nav className="flex h-full items-center gap-6">
              <button
                type="button"
                onClick={() => setActiveTab('entries')}
                className={`flex h-full items-center border-b-2 text-xs font-medium transition ${
                  activeTab === 'entries'
                    ? 'border-zinc-950 text-zinc-950'
                    : 'border-transparent text-zinc-500 hover:text-zinc-900'
                }`}
              >
                Contrôle des écritures
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('synthesis')}
                className={`flex h-full items-center border-b-2 text-xs font-medium transition ${
                  activeTab === 'synthesis'
                    ? 'border-zinc-950 text-zinc-950'
                    : 'border-transparent text-zinc-500 hover:text-zinc-900'
                }`}
              >
                Synthèse & Circuit
              </button>
            </nav>
          </div>

          <div className="flex items-center gap-2">
            {((hasData && analysis?.filename) || sessions.length > 0) && (
              <div ref={sessionMenuRef} className="relative hidden md:block">
                <button
                  type="button"
                  onClick={() => setSessionMenuOpen((open) => !open)}
                  title={
                    analysis?.external_scope?.is_external_scope
                      ? 'Grand livre externe : seuils de contrôle adaptés à ce périmètre comptable'
                      : 'Grands livres enregistrés en session'
                  }
                  className="inline-flex h-8 max-w-[280px] items-center gap-1.5 rounded border border-zinc-200 bg-[#FAFAFA] px-2.5 text-[11px] text-zinc-700 hover:border-zinc-300 hover:bg-white"
                >
                  <span className="truncate font-mono">
                    {analysis?.filename ?? `${sessions.length} session(s)`}
                  </span>
                  {analysis?.external_scope?.is_external_scope && (
                    <span className="shrink-0 border-l border-zinc-200 pl-1.5 font-sans text-[10px] font-medium text-[#D97706]">
                      Périmètre adapté
                    </span>
                  )}
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                </button>

                {sessionMenuOpen && sessions.length > 0 && (
                  <div className="absolute right-0 z-40 mt-1.5 w-[320px] rounded border border-zinc-200 bg-white py-1 shadow-sm">
                    <div className="border-b border-zinc-100 px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                      Sessions récentes
                    </div>
                    <div className="max-h-64 divide-y divide-zinc-100 overflow-y-auto">
                      {sessions.map((s) => {
                        const isCurrent = s.session_id === analysis?.session_id
                        return (
                          <div
                            key={s.session_id}
                            className={`group flex items-center justify-between gap-2 px-3 py-2 text-xs transition ${
                              isCurrent ? 'bg-zinc-50' : 'hover:bg-zinc-50'
                            }`}
                          >
                            <button
                              type="button"
                              onClick={() => void handleActivateSession(s.session_id)}
                              className="min-w-0 flex-1 text-left"
                            >
                              <div className="flex items-center gap-1.5">
                                <span
                                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                                    isCurrent ? 'bg-zinc-950' : 'bg-transparent'
                                  }`}
                                />
                                <span className="truncate font-mono font-medium text-zinc-950">
                                  {s.filename}
                                </span>
                                {s.is_external_scope && (
                                  <span className="shrink-0 text-[10px] font-medium text-[#D97706]">
                                    Adapté
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 pl-3 font-mono text-[10px] text-zinc-500 tabular-nums">
                                {formatInteger(s.row_count)} écr. ·{' '}
                                {formatInteger(s.qualified_count)}/
                                {formatInteger(s.alerts_30_plus)} qual.
                              </div>
                            </button>
                            {sessions.length > 1 && (
                              <button
                                type="button"
                                title="Supprimer cette session"
                                aria-label={`Supprimer ${s.filename}`}
                                onClick={(e) => void handleDeleteSession(s.session_id, e)}
                                className="shrink-0 rounded p-1 text-zinc-300 opacity-0 transition hover:bg-zinc-200/70 hover:text-[#DC2626] group-hover:opacity-100"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={() => {
                setError(null)
                setPendingExternalFile(null)
                setImportOpen(true)
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded border border-zinc-200 bg-white px-3 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
            >
              <Upload className="h-3.5 w-3.5 text-zinc-500" />
              Importer un grand livre (CSV)
            </button>

            <div ref={exportMenuRef} className="relative">
              <button
                type="button"
                disabled={!hasData}
                onClick={() => setExportMenuOpen((open) => !open)}
                className={`inline-flex h-8 items-center gap-1.5 rounded px-3 text-xs font-medium ${
                  hasData
                    ? 'bg-zinc-950 text-white hover:bg-zinc-800'
                    : 'cursor-not-allowed border border-zinc-200 bg-zinc-50 text-zinc-400'
                }`}
              >
                <Download className="h-3.5 w-3.5" />
                Exporter
                <ChevronDown className="h-3 w-3 opacity-70" />
              </button>

              {exportMenuOpen && hasData && (
                <div className="absolute right-0 z-40 mt-1.5 w-[220px] rounded border border-zinc-200 bg-white py-1 shadow-sm">
                  <a
                    href={getExportXlsxUrl(false)}
                    onClick={() => setExportMenuOpen(false)}
                    className="flex items-center gap-2 px-3 py-2 text-xs text-zinc-800 hover:bg-zinc-50"
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5 text-[#059669]" />
                    Classeur Excel (.xlsx)
                  </a>
                  <a
                    href={getExportReportUrl(false)}
                    onClick={() => setExportMenuOpen(false)}
                    className="flex items-center gap-2 px-3 py-2 text-xs text-zinc-800 hover:bg-zinc-50"
                  >
                    <Download className="h-3.5 w-3.5 text-zinc-500" />
                    CSV complet (≥ 30)
                  </a>
                  <a
                    href={getExportReportUrl(true)}
                    onClick={() => setExportMenuOpen(false)}
                    className="flex items-center gap-2 px-3 py-2 text-xs text-zinc-800 hover:bg-zinc-50"
                  >
                    <Download className="h-3.5 w-3.5 text-zinc-500" />
                    CSV qualifiées uniquement
                  </a>
                  <div className="my-1 border-t border-zinc-100" />
                  <button
                    type="button"
                    onClick={handlePrintSynthesis}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-zinc-800 hover:bg-zinc-50"
                  >
                    <Printer className="h-3.5 w-3.5 text-zinc-500" />
                    Imprimer synthèse (PDF)
                  </button>
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              aria-label="Paramètres de contrôle"
              title="Paramètres de contrôle"
              className="inline-flex h-8 w-8 items-center justify-center rounded border border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50 hover:text-zinc-950"
            >
              <Settings className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1440px] px-6 py-5">
        {activeTab === 'entries' ? (
          <EntriesControlPage
            analysis={analysis}
            ingesting={ingesting}
            tableLoading={tableLoading}
            error={error}
            filters={filters}
            onFilterChange={handleFilterChange}
            onSelectFile={handleEmptyDropSelect}
            onUseSample={handleUseSample}
            onSaveStatus={handleSaveStatus}
            onBulkSaveStatus={handleBulkSaveStatus}
          />
        ) : (
          <SynthesisCircuitPage
            analysis={analysis}
            sessions={sessions}
            onOpenImport={() => {
              setPendingExternalFile(null)
              setImportOpen(true)
            }}
            onUseSample={handleUseSample}
            onSelectVendor={handleSelectVendor}
          />
        )}
      </main>

      <ImportModal
        open={importOpen}
        loading={ingesting}
        error={error}
        initialFile={pendingExternalFile}
        onClose={() => {
          setPendingExternalFile(null)
          setImportOpen(false)
        }}
        onUploadFile={handleUploadFile}
        onUseSample={handleUseSample}
      />

      <SettingsModal
        open={settingsOpen}
        distributionStatus={analysis?.distribution_status}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  )
}

export default App
