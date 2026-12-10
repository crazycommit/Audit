import { useRef, useState } from 'react'
import { ArrowUpDown, ChevronLeft, ChevronRight, Search, Upload } from 'lucide-react'
import { AlertDrawer } from '../components/AlertDrawer'
import type { AlertRecord, AnalysisResponse, BackendAuditStatus } from '../types'
import {
  criticalityDotColor,
  displayAuditStatus,
  pluralize,
  shortRuleTag,
  statusDotColor,
} from '../utils/auditLabels'
import { formatCurrency, formatInteger, formatShortDateTime } from '../utils/format'

interface EntriesControlPageProps {
  analysis: AnalysisResponse | null
  ingesting: boolean
  tableLoading: boolean
  error: string | null
  filters: {
    page: number
    criticite: string
    statut: string
    search: string
    sortBy: string
    sortDir: 'asc' | 'desc'
  }
  onFilterChange: (patch: Partial<EntriesControlPageProps['filters']>) => void
  onSelectFile: (file: File) => Promise<void>
  onUseSample: () => Promise<void>
  onSaveStatus: (
    alertId: string,
    payload: {
      statut: BackendAuditStatus
      motif_fp?: string | null
      commentaire?: string
    },
  ) => Promise<void>
}

const CRIT_SEGMENTS = ['Tous', 'Critique', 'Élevé', 'Modéré'] as const

const STATUT_OPTIONS: { label: string; value: string }[] = [
  { label: 'Tous les statuts', value: 'Tous' },
  { label: 'À examiner', value: 'À vérifier' },
  { label: 'Anomalie avérée', value: 'Anomalie confirmée' },
  { label: 'Écart justifié', value: 'Faux positif' },
]

export function EntriesControlPage({
  analysis,
  ingesting,
  tableLoading,
  error,
  filters,
  onFilterChange,
  onSelectFile,
  onUseSample,
  onSaveStatus,
}: EntriesControlPageProps) {
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null)

  if (!analysis || !analysis.kpis?.total_ecritures) {
    return (
      <div className="flex min-h-[calc(100vh-120px)] items-center justify-center">
        <div className="w-full max-w-[480px] rounded-md border border-zinc-200 bg-white p-6">
          <div
            onDragOver={(e) => {
              e.preventDefault()
              setDragActive(true)
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragActive(false)
              const f = e.dataTransfer.files?.[0]
              if (f) void onSelectFile(f)
            }}
            onClick={() => inputRef.current?.click()}
            className={`flex cursor-pointer flex-col items-center justify-center rounded border border-dashed px-6 py-12 text-center transition ${
              dragActive
                ? 'border-zinc-950 bg-zinc-50'
                : 'border-zinc-300 bg-[#FAFAFA] hover:border-zinc-400'
            }`}
          >
            <input
              ref={inputRef}
              type="file"
              accept=".csv,text/csv"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) void onSelectFile(f)
                e.target.value = ''
              }}
            />
            <Upload className="h-4 w-4 text-zinc-500" />
            <span className="mt-2.5 text-xs font-medium text-zinc-950">
              {ingesting ? 'Chargement...' : 'Importer un grand livre (CSV)'}
            </span>
            <span className="mt-1 font-mono text-[11px] text-zinc-500">
              Glisser-déposer ou parcourir
            </span>
          </div>

          {error && (
            <div className="mt-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {error}
            </div>
          )}

          <div className="mt-4 flex justify-center">
            <button
              type="button"
              disabled={ingesting}
              onClick={() => void onUseSample()}
              className="text-xs font-medium text-zinc-600 underline decoration-zinc-300 underline-offset-4 hover:text-zinc-950 disabled:opacity-40"
            >
              Utiliser un fichier d'exemple
            </button>
          </div>
        </div>
      </div>
    )
  }

  const { kpis, alerts } = analysis
  const selectedIndex = selectedAlertId
    ? alerts.items.findIndex((a) => a.alert_id === selectedAlertId)
    : -1
  const selectedAlert: AlertRecord | null =
    selectedIndex >= 0 ? alerts.items[selectedIndex] : null
  const highRatePct =
    kpis.total_ecritures > 0
      ? ((kpis.nb_critiques_elevees / kpis.total_ecritures) * 100).toFixed(1)
      : '0.0'

  const toggleSort = (col: string) => {
    if (filters.sortBy === col) {
      onFilterChange({
        sortDir: filters.sortDir === 'desc' ? 'asc' : 'desc',
        page: 1,
      })
    } else {
      onFilterChange({ sortBy: col, sortDir: 'desc', page: 1 })
    }
  }

  return (
    <div className="space-y-4">
      {/* 1. Single horizontal KPI strip */}
      <div className="grid grid-cols-2 divide-y divide-zinc-200 border border-zinc-200 bg-white sm:grid-cols-4 sm:divide-x sm:divide-y-0">
        <div className="px-4 py-3">
          <div className="text-[11px] font-medium text-zinc-500">Écritures</div>
          <div className="mt-1 font-mono text-lg font-semibold text-zinc-950 tabular-nums">
            {formatInteger(kpis.total_ecritures)}
          </div>
        </div>
        <div className="px-4 py-3">
          <div className="text-[11px] font-medium text-zinc-500">Alertes ≥ 50</div>
          <div className="mt-1 font-mono text-lg font-semibold text-zinc-950 tabular-nums">
            {formatInteger(kpis.nb_critiques_elevees)}{' '}
            <span className="text-xs font-normal text-zinc-500">· {highRatePct} %</span>
          </div>
        </div>
        <div className="px-4 py-3">
          <div className="text-[11px] font-medium text-zinc-500">Montant à risque (≥ 30)</div>
          <div className="mt-1 font-mono text-lg font-semibold text-zinc-950 tabular-nums">
            {formatCurrency(kpis.montant_a_risque)}
          </div>
        </div>
        <div className="px-4 py-3">
          <div className="text-[11px] font-medium text-zinc-500">Qualifiées</div>
          <div className="mt-1 font-mono text-lg font-semibold text-zinc-950 tabular-nums">
            {formatInteger(kpis.nb_qualifiees)}{' '}
            <span className="text-xs font-normal text-zinc-500">
              / {formatInteger(kpis.nb_alertes)}
            </span>
          </div>
        </div>
      </div>

      {/* 2. Single-line filter bar (aligned h-9 controls) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-zinc-400" />
            <input
              type="text"
              value={filters.search}
              onChange={(e) => onFilterChange({ search: e.target.value, page: 1 })}
              placeholder="ID, fournisseur..."
              className="h-9 w-56 rounded border border-zinc-200 bg-white pl-8 pr-2.5 text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none"
            />
          </div>

          <div className="inline-flex h-9 items-center rounded border border-zinc-200 bg-white p-0.5">
            {CRIT_SEGMENTS.map((seg) => {
              const active = filters.criticite === seg
              return (
                <button
                  key={seg}
                  type="button"
                  onClick={() => onFilterChange({ criticite: seg, page: 1 })}
                  className={`flex h-7 items-center rounded-sm px-2.5 text-xs font-medium transition ${
                    active
                      ? 'bg-zinc-950 text-white'
                      : 'text-zinc-600 hover:text-zinc-950'
                  }`}
                >
                  {seg}
                </button>
              )
            })}
          </div>

          <select
            value={filters.statut}
            onChange={(e) => onFilterChange({ statut: e.target.value, page: 1 })}
            className="h-9 rounded border border-zinc-200 bg-white px-2.5 text-xs text-zinc-800 focus:border-zinc-950 focus:outline-none"
          >
            {STATUT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="font-mono text-xs text-zinc-500 tabular-nums">
          {formatInteger(alerts.total)} {pluralize(alerts.total, 'écriture', 'écritures')}
        </div>
      </div>

      {/* 3. Full-width 6-column table */}
      <div className="overflow-hidden border border-zinc-200 bg-white">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="h-9 border-b border-zinc-200 bg-[#FAFAFA] text-[11px] font-medium text-zinc-500">
                <th className="w-24 px-4">
                  <button
                    type="button"
                    onClick={() => toggleSort('score_risque')}
                    className="inline-flex items-center gap-1 hover:text-zinc-950"
                  >
                    Indice <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-4">Écriture</th>
                <th className="px-4">
                  <button
                    type="button"
                    onClick={() => toggleSort('date_saisie')}
                    className="inline-flex items-center gap-1 hover:text-zinc-950"
                  >
                    Fournisseur <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-4 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('montant')}
                    className="inline-flex items-center gap-1 hover:text-zinc-950"
                  >
                    Montant <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-4">Motif</th>
                <th className="px-4">Statut</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200">
              {tableLoading ? (
                <tr>
                  <td colSpan={6} className="h-24 text-center text-zinc-500">
                    Chargement...
                  </td>
                </tr>
              ) : alerts.items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="h-24 text-center text-zinc-500">
                    Aucun résultat
                  </td>
                </tr>
              ) : (
                alerts.items.map((item) => {
                  const primaryTag =
                    item.regles_declenchees.length > 0
                      ? shortRuleTag(item.regles_declenchees[0])
                      : 'Écart comportemental'
                  const extraCount =
                    item.regles_declenchees.length > 1
                      ? item.regles_declenchees.length - 1
                      : 0

                  const isSelected = item.alert_id === selectedAlertId

                  return (
                    <tr
                      key={item.alert_id}
                      onClick={() => setSelectedAlertId(item.alert_id)}
                      className={`h-11 cursor-pointer transition ${
                        isSelected ? 'bg-zinc-100' : 'hover:bg-zinc-50'
                      }`}
                    >
                      <td className="whitespace-nowrap px-4">
                        <div className="inline-flex items-center gap-2 font-mono font-semibold text-zinc-950 tabular-nums">
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${criticalityDotColor(item.criticite)}`}
                          />
                          {item.score_risque.toFixed(1)}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-zinc-900 tabular-nums">
                            {item.id_ecriture}
                          </span>
                          {item.is_closing_period && (
                            <span className="rounded border border-zinc-200 px-1 py-0.5 text-[10px] text-zinc-500">
                              Clôture
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4">
                        <span className="font-mono text-zinc-900">{item.fournisseur}</span>
                        <span className="ml-2 font-mono text-[11px] text-zinc-400 tabular-nums">
                          {formatShortDateTime(item.date_saisie)}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-4 text-right font-mono font-medium text-zinc-950 tabular-nums">
                        {formatCurrency(item.montant)}
                      </td>
                      <td className="whitespace-nowrap px-4">
                        <div className="inline-flex items-center gap-1">
                          <span className="rounded bg-zinc-100 px-1.5 py-0.5 text-[11px] text-zinc-700">
                            {primaryTag}
                          </span>
                          {extraCount > 0 && (
                            <span className="font-mono text-[11px] text-zinc-500">
                              +{extraCount}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4">
                        <span className="inline-flex items-center gap-1.5 text-zinc-700">
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${statusDotColor(item.statut_audit)}`}
                          />
                          {displayAuditStatus(item.statut_audit)}
                        </span>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="flex h-10 items-center justify-between border-t border-zinc-200 px-4 text-xs text-zinc-500">
          <span className="font-mono tabular-nums">
            Page {alerts.page} / {alerts.total_pages}
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={alerts.page <= 1}
              onClick={() => onFilterChange({ page: alerts.page - 1 })}
              className="inline-flex h-7 items-center gap-1 rounded border border-zinc-200 px-2 text-xs text-zinc-700 hover:bg-zinc-50 disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Précédent
            </button>
            <button
              type="button"
              disabled={alerts.page >= alerts.total_pages}
              onClick={() => onFilterChange({ page: alerts.page + 1 })}
              className="inline-flex h-7 items-center gap-1 rounded border border-zinc-200 px-2 text-xs text-zinc-700 hover:bg-zinc-50 disabled:opacity-40"
            >
              Suivant
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* 4. Slide-over Drawer */}
      <AlertDrawer
        alert={selectedAlert}
        currentIndex={selectedIndex}
        totalOnPage={alerts.items.length}
        onPrev={() => {
          if (selectedIndex > 0) {
            setSelectedAlertId(alerts.items[selectedIndex - 1].alert_id)
          }
        }}
        onNext={() => {
          if (selectedIndex >= 0 && selectedIndex < alerts.items.length - 1) {
            setSelectedAlertId(alerts.items[selectedIndex + 1].alert_id)
          }
        }}
        onClose={() => setSelectedAlertId(null)}
        onSaveStatus={onSaveStatus}
      />
    </div>
  )
}
