import { useCallback, useEffect, useState } from 'react'
import { Download, Settings, Upload } from 'lucide-react'
import { ImportModal } from './components/ImportModal'
import { SettingsModal } from './components/SettingsModal'
import { EntriesControlPage } from './pages/EntriesControlPage'
import { SynthesisCircuitPage } from './pages/SynthesisCircuitPage'
import {
  analyzeCsvFile,
  analyzeSampleLedger,
  fetchAlerts,
  fetchHealth,
  getExportReportUrl,
  updateAlertStatus,
} from './services/api'
import { hasExactStandardSchema, inspectCsvFile } from './utils/csvMapping'
import type { AnalysisResponse, BackendAuditStatus } from './types'

type ActiveTab = 'entries' | 'synthesis'

interface FilterState {
  page: number
  criticite: string
  statut: string
  search: string
  sortBy: string
  sortDir: 'asc' | 'desc'
}

const DEFAULT_FILTERS: FilterState = {
  page: 1,
  criticite: 'Tous',
  statut: 'Tous',
  search: '',
  sortBy: 'score_risque',
  sortDir: 'desc',
}

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('entries')
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null)
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
  const [ingesting, setIngesting] = useState(false)
  const [tableLoading, setTableLoading] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [pendingExternalFile, setPendingExternalFile] = useState<File | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    void (async () => {
      try {
        const h = await fetchHealth()
        if (h.active_session_rows > 0) {
          const existing = await fetchAlerts({ page: 1, pageSize: 25 })
          setAnalysis(existing)
        }
      } catch (err) {
        setError(
          err instanceof Error ? err.message : 'Service de contrôle indisponible.',
        )
      }
    })()
  }, [])

  const reloadAlerts = useCallback(async (next: FilterState) => {
    setTableLoading(true)
    try {
      const res = await fetchAlerts({
        page: next.page,
        pageSize: 25,
        criticite: next.criticite,
        statut: next.statut,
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
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Erreur de chargement.')
    } finally {
      setIngesting(false)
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
  }

  const hasData = Boolean(analysis && analysis.kpis?.total_ecritures)

  return (
    <div className="min-h-screen bg-[#FAFAFA] text-zinc-950">
      {/* Single 56px fixed top navigation */}
      <header className="sticky top-0 z-30 h-14 border-b border-zinc-200 bg-white">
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
            {hasData && analysis?.filename && (
              <span
                title={
                  analysis.external_scope?.is_external_scope
                    ? 'Grand livre externe : seuils de contrôle adaptés à ce périmètre comptable'
                    : 'Grand livre actif en session'
                }
                className="hidden h-8 max-w-[260px] items-center gap-1.5 rounded border border-zinc-200 bg-[#FAFAFA] px-2.5 text-[11px] text-zinc-600 md:inline-flex"
              >
                <span className="truncate font-mono">{analysis.filename}</span>
                {analysis.external_scope?.is_external_scope && (
                  <span className="shrink-0 border-l border-zinc-200 pl-1.5 font-sans text-[10px] font-medium text-[#D97706]">
                    Périmètre adapté
                  </span>
                )}
              </span>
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

            <a
              href={hasData ? getExportReportUrl() : undefined}
              aria-disabled={!hasData}
              onClick={(e) => {
                if (!hasData) e.preventDefault()
              }}
              className={`inline-flex h-8 items-center gap-1.5 rounded px-3 text-xs font-medium ${
                hasData
                  ? 'bg-zinc-950 text-white hover:bg-zinc-800'
                  : 'cursor-not-allowed border border-zinc-200 bg-zinc-50 text-zinc-400'
              }`}
            >
              <Download className="h-3.5 w-3.5" />
              Exporter le rapport
            </a>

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
          />
        ) : (
          <SynthesisCircuitPage
            analysis={analysis}
            onOpenImport={() => {
              setPendingExternalFile(null)
              setImportOpen(true)
            }}
            onUseSample={handleUseSample}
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
