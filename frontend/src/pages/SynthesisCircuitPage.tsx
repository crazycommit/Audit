import { useEffect, useState } from 'react'
import { ArrowRight, ChevronRight } from 'lucide-react'
import { SelectMenu } from '../components/SelectMenu'
import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { compareSessions, fetchAuditTrail } from '../services/api'
import type {
  AnalysisResponse,
  AuditEvent,
  SessionComparison,
  SessionSummary,
} from '../types'
import { displayAuditStatus, pluralize, shortRuleTag } from '../utils/auditLabels'
import { formatCurrency, formatInteger, formatShortDateTime } from '../utils/format'

interface SynthesisCircuitPageProps {
  analysis: AnalysisResponse | null
  sessions: SessionSummary[]
  onOpenImport: () => void
  onUseSample: () => Promise<void>
  onSelectVendor: (vendor: string) => void
}

export function SynthesisCircuitPage({
  analysis,
  sessions,
  onOpenImport,
  onUseSample,
  onSelectVendor,
}: SynthesisCircuitPageProps) {
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([])
  const [compareBaseId, setCompareBaseId] = useState<number | null>(null)
  const [comparison, setComparison] = useState<SessionComparison | null>(null)

  const otherSessions = sessions.filter(
    (s) => s.session_id !== analysis?.session_id,
  )
  const effectiveCompareId =
    compareBaseId && otherSessions.some((s) => s.session_id === compareBaseId)
      ? compareBaseId
      : (otherSessions[0]?.session_id ?? null)

  useEffect(() => {
    if (!analysis?.session_id) {
      setAuditEvents([])
      return
    }
    let active = true
    void fetchAuditTrail(undefined, 12)
      .then((res) => {
        if (active) setAuditEvents(res.events ?? [])
      })
      .catch(() => {
        if (active) setAuditEvents([])
      })
    return () => {
      active = false
    }
  }, [analysis?.session_id, analysis?.kpis?.nb_qualifiees])

  useEffect(() => {
    if (!analysis?.session_id || !effectiveCompareId) {
      setComparison(null)
      return
    }
    let active = true
    void compareSessions(effectiveCompareId, analysis.session_id)
      .then((res) => {
        if (active) setComparison(res)
      })
      .catch(() => {
        if (active) setComparison(null)
      })
    return () => {
      active = false
    }
  }, [analysis?.session_id, effectiveCompareId])
  if (!analysis || !analysis.kpis?.total_ecritures) {
    return (
      <div className="flex min-h-[calc(100vh-120px)] items-center justify-center">
        <div className="w-full max-w-[440px] rounded-md border border-zinc-200 bg-white p-6 text-center">
          <div className="text-xs font-medium text-zinc-900">Aucun grand livre importé</div>
          <div className="mt-4 flex items-center justify-center gap-3">
            <button
              type="button"
              onClick={onOpenImport}
              className="rounded border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-800 hover:bg-zinc-50"
            >
              Importer un grand livre (CSV)
            </button>
            <button
              type="button"
              onClick={() => void onUseSample()}
              className="text-xs font-medium text-zinc-600 underline decoration-zinc-300 underline-offset-4 hover:text-zinc-950"
            >
              Utiliser un fichier d'exemple
            </button>
          </div>
        </div>
      </div>
    )
  }

  const { kpis, charts } = analysis
  const modereCount = kpis.repartition_criticite.Modéré ?? 0
  const fpData = charts.fp_by_reason ?? []
  const ruleData = (charts.rules_breakdown ?? []).map((item) => ({
    motif: shortRuleTag(item.motif),
    count: item.count,
  }))
  const alertBins = (charts.score_distribution ?? []).filter((b) => b.min >= 30)
  const topVendors = (charts.top_vendors ?? []).slice(0, 8)
  const benfordDigits = charts.benford_digits ?? []
  const maxBenfordDeviation = benfordDigits.reduce(
    (acc, item) => Math.max(acc, Math.abs(item.deviation_pct)),
    0,
  )
  const checks = charts.accounting_checks

  const formatDeltaInt = (val: number) => `${val > 0 ? '+' : ''}${formatInteger(val)}`
  const formatDeltaCurrency = (val: number) =>
    `${val > 0 ? '+' : ''}${formatCurrency(val)}`

  const stages = [
    {
      num: '1',
      title: 'Analyse automatique',
      value: `${formatInteger(kpis.nb_alertes)} / ${formatInteger(kpis.total_ecritures)}`,
    },
    {
      num: '2',
      title: 'Revue N1 (Contrôleur)',
      value: `${formatInteger(modereCount)} ${pluralize(modereCount, 'dossier', 'dossiers')}`,
    },
    {
      num: '3',
      title: 'Investigation N2 (DAF)',
      value: `${formatInteger(kpis.nb_critiques_elevees)} ${pluralize(kpis.nb_critiques_elevees, 'dossier', 'dossiers')}`,
    },
    {
      num: '4',
      title: 'Clôture & Archivage',
      value: `${formatInteger(kpis.nb_qualifiees)} ${pluralize(kpis.nb_qualifiees, 'traitée', 'traitées')}`,
    },
  ]

  return (
    <div className="space-y-4">
      {/* Executive header visible in PDF / print mode only */}
      <div className="hidden items-baseline justify-between border-b border-zinc-950 pb-3 print:flex">
        <div>
          <div className="text-base font-semibold text-zinc-950">
            AuditLedger — Synthèse de contrôle comptable
          </div>
          <div className="mt-0.5 font-mono text-xs text-zinc-600">
            Grand livre : {analysis.filename ?? 'Session'}
          </div>
        </div>
        <div className="text-right font-mono text-xs text-zinc-700 tabular-nums">
          <div>
            {formatInteger(kpis.total_ecritures)} écritures ·{' '}
            {formatInteger(kpis.nb_critiques_elevees)} alertes ≥ 50
          </div>
          <div>Montant à risque (≥ 30) : {formatCurrency(kpis.montant_a_risque)}</div>
        </div>
      </div>

      {/* Top 2-column block: 100% from imported CSV */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Left: Écarts justifiés & Statuts */}
        <div className="border border-zinc-200 bg-white p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              {fpData.length > 0
                ? 'Motifs d’écarts justifiés'
                : 'Répartition des contrôles (lot importé)'}
            </h2>
            <span className="font-mono text-xs text-zinc-500 tabular-nums">
              {formatInteger(kpis.nb_faux_positifs)}{' '}
              {pluralize(kpis.nb_faux_positifs, 'justifié', 'justifiés')} ·{' '}
              {formatInteger(kpis.nb_anomalies_confirmees)}{' '}
              {pluralize(kpis.nb_anomalies_confirmees, 'avérée', 'avérées')}
            </span>
          </div>

          <div className="mt-4 h-[180px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={fpData.length > 0 ? fpData : ruleData}
                layout="vertical"
                margin={{ top: 0, right: 16, left: 0, bottom: 0 }}
              >
                <XAxis
                  type="number"
                  tick={{ fontSize: 11, fill: '#71717A' }}
                  axisLine={false}
                  tickLine={false}
                  allowDecimals={false}
                />
                <YAxis
                  type="category"
                  dataKey="motif"
                  width={155}
                  tick={{ fontSize: 11, fill: '#09090B' }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  formatter={(v: number) => [
                    formatInteger(v),
                    pluralize(v, 'écriture', 'écritures'),
                  ]}
                  contentStyle={{
                    fontSize: '12px',
                    borderRadius: '4px',
                    borderColor: '#E4E4E7',
                  }}
                />
                <Bar
                  dataKey="count"
                  fill={fpData.length > 0 ? '#059669' : '#09090B'}
                  barSize={16}
                  radius={[0, 2, 2, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="mt-3 grid grid-cols-3 divide-x divide-zinc-200 border-t border-zinc-200 pt-3 text-xs">
            <div className="pr-3">
              <div className="text-[11px] text-zinc-500">À examiner</div>
              <div className="mt-0.5 font-mono font-semibold text-zinc-950 tabular-nums">
                {formatInteger(kpis.nb_a_verifier)}
              </div>
            </div>
            <div className="px-3">
              <div className="text-[11px] text-zinc-500">Écart justifié</div>
              <div className="mt-0.5 font-mono font-semibold text-[#059669] tabular-nums">
                {formatInteger(kpis.nb_faux_positifs)}
              </div>
            </div>
            <div className="pl-3">
              <div className="text-[11px] text-zinc-500">En attente (≥ 30)</div>
              <div className="mt-0.5 font-mono font-semibold text-zinc-950 tabular-nums">
                {formatCurrency(kpis.montant_en_attente)}
              </div>
            </div>
          </div>
        </div>

        {/* Right: Distribution des alertes (indice >= 30 only) */}
        <div className="border border-zinc-200 bg-white p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              DISTRIBUTION DES ALERTES (INDICE ≥ 30)
            </h2>
            <span className="font-mono text-xs text-zinc-500 tabular-nums">
              {kpis.repartition_criticite.Critique} crit. ·{' '}
              {kpis.repartition_criticite.Élevé} élev. · {modereCount} mod.
            </span>
          </div>

          <div className="mt-4 h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={alertBins}
                margin={{ top: 8, right: 8, left: -16, bottom: 0 }}
              >
                <XAxis
                  dataKey="tranche"
                  tick={{ fontSize: 11, fill: '#71717A' }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: '#71717A' }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  formatter={(v: number) => [
                    formatInteger(v),
                    pluralize(v, 'alerte', 'alertes'),
                  ]}
                  contentStyle={{
                    fontSize: '12px',
                    borderRadius: '4px',
                    borderColor: '#E4E4E7',
                  }}
                />
                <Bar dataKey="alertes" radius={[2, 2, 0, 0]}>
                  {alertBins.map((entry) => (
                    <Cell
                      key={entry.tranche}
                      fill={
                        entry.min >= 70
                          ? '#DC2626'
                          : entry.min >= 50
                            ? '#D97706'
                            : '#52525B'
                      }
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Middle 2-column block: Top Vendors + Benford 1st digit check */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="border border-zinc-200 bg-white p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              Top fournisseurs à surveiller
            </h2>
            <span className="font-mono text-xs text-zinc-500 tabular-nums">
              {formatInteger(topVendors.length)} {pluralize(topVendors.length, 'tiers', 'tiers')}
            </span>
          </div>

          {topVendors.length === 0 ? (
            <div className="flex h-[200px] items-center justify-center text-xs text-zinc-400">
              Aucun tiers en alerte
            </div>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="h-8 border-b border-zinc-200 text-[11px] font-medium text-zinc-500">
                    <th className="pr-3">Fournisseur</th>
                    <th className="px-2 text-right">Alertes</th>
                    <th className="px-2 text-right">Crit. / Élev.</th>
                    <th className="pl-2 text-right">Montant</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200">
                  {topVendors.map((vendor) => (
                    <tr
                      key={vendor.fournisseur}
                      onClick={() => onSelectVendor(vendor.fournisseur)}
                      title={`Filtrer les écritures de ${vendor.fournisseur}`}
                      className="group h-9 cursor-pointer transition hover:bg-zinc-50"
                    >
                      <td className="max-w-[180px] truncate pr-3 font-mono font-medium text-zinc-950">
                        <span className="inline-flex items-center gap-1">
                          <span className="truncate">{vendor.fournisseur}</span>
                          <ChevronRight className="h-3 w-3 shrink-0 text-zinc-300 transition group-hover:text-zinc-950" />
                        </span>
                      </td>
                      <td className="px-2 text-right font-mono text-zinc-700 tabular-nums">
                        {formatInteger(vendor.nb_alertes)}
                      </td>
                      <td className="px-2 text-right font-mono text-zinc-950 tabular-nums">
                        {formatInteger(vendor.nb_critiques_elevees)}
                      </td>
                      <td className="pl-2 text-right font-mono font-semibold text-zinc-950 tabular-nums">
                        {formatCurrency(vendor.montant_risque)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="border border-zinc-200 bg-white p-5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              Loi de Benford (1er chiffre)
            </h2>
            <div className="flex items-center gap-3 font-mono text-[11px] text-zinc-500 tabular-nums">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-zinc-950" /> Réel
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-zinc-300" /> Théorique
              </span>
              <span>
                Écart max : {maxBenfordDeviation.toFixed(1).replace('.', ',')} pts
              </span>
            </div>
          </div>

          <div className="mt-4 h-[200px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={benfordDigits}
                margin={{ top: 8, right: 8, left: -16, bottom: 0 }}
              >
                <XAxis
                  dataKey="digit"
                  tick={{ fontSize: 11, fill: '#71717A' }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: '#71717A' }}
                  axisLine={false}
                  tickLine={false}
                  unit="%"
                />
                <Tooltip
                  formatter={(v: number, name: string, item) => {
                    if (name === 'actual_pct') {
                      const dev = item?.payload?.deviation_pct ?? 0
                      const sign = dev > 0 ? '+' : ''
                      return [
                        `${v.toFixed(1).replace('.', ',')} % (${sign}${dev.toFixed(1).replace('.', ',')} pts)`,
                        'Réel',
                      ]
                    }
                    return [`${v.toFixed(1).replace('.', ',')} %`, 'Théorique']
                  }}
                  contentStyle={{
                    fontSize: '12px',
                    borderRadius: '4px',
                    borderColor: '#E4E4E7',
                  }}
                />
                <Bar dataKey="actual_pct" barSize={14} radius={[2, 2, 0, 0]}>
                  {benfordDigits.map((entry) => (
                    <Cell
                      key={entry.digit}
                      fill={Math.abs(entry.deviation_pct) >= 5.0 ? '#D97706' : '#09090B'}
                    />
                  ))}
                </Bar>
                <Bar dataKey="expected_pct" fill="#D4D4D8" barSize={14} radius={[2, 2, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Deterministic accounting integrity strip */}
      {checks && (
        <div className="print-avoid-break border border-zinc-200 bg-white">
          <div className="border-b border-zinc-200 px-5 py-2.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
            Contrôles complémentaires du grand livre
          </div>
          <div className="grid grid-cols-2 divide-y divide-zinc-200 sm:grid-cols-4 sm:divide-x sm:divide-y-0">
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Montants ronds (≥ 5 k€)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatInteger(checks.round_amounts_count)}
                <span className="ml-2 text-xs font-normal text-zinc-500">
                  · {formatCurrency(checks.round_amounts_total)}
                </span>
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Références répétées</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatInteger(checks.duplicate_refs_count)}
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Saisies week-end (hors automate)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatInteger(checks.weekend_manual_count)}
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Clôture (20–31 déc.)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatInteger(checks.closing_period_count)}
                <span className="ml-2 text-xs font-normal text-zinc-500">
                  · {formatCurrency(checks.closing_period_amount)}
                </span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Inter-session comparison when 2+ ledgers exist */}
      {comparison && otherSessions.length > 0 && (
        <div className="print-avoid-break border border-zinc-200 bg-white">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 px-5 py-2.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              Comparatif inter-sessions
            </h2>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-zinc-500">Base :</span>
              <SelectMenu
                value={String(effectiveCompareId ?? '')}
                options={otherSessions.map((s) => ({
                  value: String(s.session_id),
                  label: s.filename,
                }))}
                ariaLabel="Session de référence"
                size="xs"
                align="right"
                mono
                onChange={(val) => setCompareBaseId(Number(val))}
              />
            </div>
          </div>

          <div className="grid grid-cols-2 divide-y divide-zinc-200 sm:grid-cols-4 sm:divide-x sm:divide-y-0">
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Écritures (Δ)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatDeltaInt(comparison.deltas.ecritures)}
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Alertes ≥ 50 (Δ)</div>
              <div
                className={`mt-1 font-mono text-sm font-semibold tabular-nums ${
                  comparison.deltas.alertes_50 > 0
                    ? 'text-[#DC2626]'
                    : comparison.deltas.alertes_50 < 0
                      ? 'text-[#059669]'
                      : 'text-zinc-950'
                }`}
              >
                {formatDeltaInt(comparison.deltas.alertes_50)}
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Montant à risque (Δ)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {formatDeltaCurrency(comparison.deltas.montant_a_risque)}
              </div>
            </div>
            <div className="px-5 py-3">
              <div className="text-[11px] text-zinc-500">Benford max (Δ pts)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {comparison.deltas.benford_max_pts > 0 ? '+' : ''}
                {comparison.deltas.benford_max_pts.toFixed(1).replace('.', ',')} pts
              </div>
            </div>
          </div>

          {comparison.new_risky_vendors.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-t border-zinc-200 bg-[#FAFAFA] px-5 py-2.5 text-xs">
              <span className="mr-1 text-[11px] font-medium text-zinc-500">
                Nouveaux tiers ≥ 50 :
              </span>
              {comparison.new_risky_vendors.map((v) => (
                <button
                  key={v.fournisseur}
                  type="button"
                  onClick={() => onSelectVendor(v.fournisseur)}
                  className="inline-flex items-center gap-1 rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-900 hover:border-zinc-950"
                >
                  <span>{v.fournisseur}</span>
                  <span className="text-zinc-400">· {v.nb_critiques_elevees}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Bottom block: 4 compact horizontal control stages */}
      <div className="print-avoid-break border border-zinc-200 bg-white p-5">
        <div className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
          Circuit de contrôle
        </div>
        <div className="grid grid-cols-1 gap-2 md:grid-cols-7 md:items-stretch">
          {stages.map((st, idx) => (
            <div key={st.num} className="contents">
              <div className="flex h-full flex-col justify-between rounded border border-zinc-200 bg-[#FAFAFA] px-4 py-3 md:col-span-1">
                <div>
                  <div className="font-mono text-[11px] text-zinc-400">0{st.num}</div>
                  <div className="mt-0.5 text-xs font-medium text-zinc-950">{st.title}</div>
                </div>
                <div className="mt-2 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                  {st.value}
                </div>
              </div>
              {idx < stages.length - 1 && (
                <div className="hidden items-center justify-center text-zinc-300 md:flex">
                  <ArrowRight className="h-4 w-4" />
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Audit decision log */}
      {auditEvents.length > 0 && (
        <div className="print-avoid-break border border-zinc-200 bg-white">
          <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-2.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
              Journal des décisions d'audit
            </h2>
            <span className="font-mono text-[11px] text-zinc-500 tabular-nums">
              {formatInteger(auditEvents.length)}{' '}
              {pluralize(auditEvents.length, 'action récente', 'actions récentes')}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="h-8 border-b border-zinc-200 bg-[#FAFAFA] text-[11px] font-medium text-zinc-500">
                  <th className="px-5">Date UTC</th>
                  <th className="px-3">Écriture</th>
                  <th className="px-3">Fournisseur</th>
                  <th className="px-3">Transition</th>
                  <th className="px-5">Motif / Note</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-200">
                {auditEvents.map((ev) => (
                  <tr key={ev.id} className="h-9 hover:bg-zinc-50">
                    <td className="whitespace-nowrap px-5 font-mono text-[11px] text-zinc-500 tabular-nums">
                      {formatShortDateTime(ev.changed_at)}
                    </td>
                    <td className="whitespace-nowrap px-3 font-mono text-zinc-950 tabular-nums">
                      {ev.id_ecriture}
                    </td>
                    <td className="whitespace-nowrap px-3 font-mono text-zinc-700">
                      {ev.fournisseur}
                    </td>
                    <td className="whitespace-nowrap px-3 text-zinc-900">
                      <span className="text-zinc-500">
                        {displayAuditStatus(ev.old_statut)}
                      </span>{' '}
                      →{' '}
                      <span className="font-medium">
                        {displayAuditStatus(ev.new_statut)}
                      </span>
                    </td>
                    <td className="max-w-[260px] truncate px-5 text-zinc-600">
                      {[ev.motif_fp, ev.commentaire].filter(Boolean).join(' · ') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
