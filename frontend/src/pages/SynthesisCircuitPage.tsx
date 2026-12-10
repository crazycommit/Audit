import { ArrowRight } from 'lucide-react'
import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { AnalysisResponse } from '../types'
import { pluralize, shortRuleTag } from '../utils/auditLabels'
import { formatCurrency, formatInteger } from '../utils/format'

interface SynthesisCircuitPageProps {
  analysis: AnalysisResponse | null
  onOpenImport: () => void
  onUseSample: () => Promise<void>
}

export function SynthesisCircuitPage({
  analysis,
  onOpenImport,
  onUseSample,
}: SynthesisCircuitPageProps) {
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

      {/* Bottom block: 4 compact horizontal control stages */}
      <div className="border border-zinc-200 bg-white p-5">
        <div className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-500">
          Circuit de contrôle
        </div>
        <div className="grid grid-cols-1 gap-2 md:grid-cols-7 md:items-center">
          {stages.map((st, idx) => (
            <div key={st.num} className="contents">
              <div className="rounded border border-zinc-200 bg-[#FAFAFA] px-4 py-3 md:col-span-1">
                <div className="font-mono text-[11px] text-zinc-400">0{st.num}</div>
                <div className="mt-0.5 text-xs font-medium text-zinc-950">{st.title}</div>
                <div className="mt-2 font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                  {st.value}
                </div>
              </div>
              {idx < stages.length - 1 && (
                <div className="hidden justify-center text-zinc-300 md:flex">
                  <ArrowRight className="h-4 w-4" />
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
