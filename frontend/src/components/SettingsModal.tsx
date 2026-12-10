import { X } from 'lucide-react'
import type { DistributionStatus } from '../types'
import { CONTROL_SETTINGS } from '../utils/auditLabels'

interface SettingsModalProps {
  open: boolean
  distributionStatus?: DistributionStatus
  onClose: () => void
}

const COHERENCE_LABELS: Record<
  Exclude<DistributionStatus, 'non_applicable'>,
  { label: string; dot: string }
> = {
  stable: { label: 'Stable', dot: 'bg-[#059669]' },
  variation_moderee: { label: 'Variation modérée', dot: 'bg-[#D97706]' },
  variation_elevee: { label: 'Variation élevée', dot: 'bg-[#DC2626]' },
}

export function SettingsModal({
  open,
  distributionStatus,
  onClose,
}: SettingsModalProps) {
  if (!open) return null

  const coherence =
    distributionStatus && distributionStatus !== 'non_applicable'
      ? COHERENCE_LABELS[distributionStatus]
      : null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-zinc-950/20" onClick={onClose} />
      <div className="relative z-10 w-full max-w-[420px] rounded-md border border-zinc-200 bg-white p-5">
        <div className="flex items-center justify-between border-b border-zinc-200 pb-3">
          <h2 className="text-sm font-semibold text-zinc-950">
            Paramètres de contrôle
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-900"
            aria-label="Fermer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <dl className="mt-3 divide-y divide-zinc-200">
          {CONTROL_SETTINGS.map((item) => (
            <div
              key={item.label}
              className="flex items-center justify-between py-2.5 text-xs"
            >
              <dt className="text-zinc-600">{item.label}</dt>
              <dd className="font-mono font-medium tabular-nums text-zinc-950">
                {item.value}
              </dd>
            </div>
          ))}

          {coherence && (
            <div className="flex items-center justify-between gap-3 py-2.5 text-xs">
              <dt className="text-zinc-600">
                Cohérence du lot par rapport à l'historique
              </dt>
              <dd className="inline-flex shrink-0 items-center gap-1.5 font-medium text-zinc-950">
                <span className={`h-1.5 w-1.5 rounded-full ${coherence.dot}`} />
                {coherence.label}
              </dd>
            </div>
          )}
        </dl>

        <div className="mt-4 flex justify-end border-t border-zinc-200 pt-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
          >
            Fermer
          </button>
        </div>
      </div>
    </div>
  )
}
