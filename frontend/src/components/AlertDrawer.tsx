import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronUp, X } from 'lucide-react'
import type { AlertRecord, BackendAuditStatus } from '../types'
import {
  JUSTIFIED_MOTIFS,
  cleanSignalsList,
  criticalityDotColor,
  displayUser,
} from '../utils/auditLabels'
import { formatCurrency, formatShortDateTime } from '../utils/format'

interface AlertDrawerProps {
  alert: AlertRecord | null
  currentIndex?: number
  totalOnPage?: number
  onPrev?: () => void
  onNext?: () => void
  onClose: () => void
  onSaveStatus: (
    alertId: string,
    payload: {
      statut: BackendAuditStatus
      motif_fp?: string | null
      commentaire?: string
    },
  ) => Promise<void>
}

const AUDIT_ACTIONS: { value: BackendAuditStatus; label: string }[] = [
  { value: 'À vérifier', label: 'À examiner' },
  { value: 'Anomalie confirmée', label: 'Anomalie avérée' },
  { value: 'Faux positif', label: 'Écart justifié' },
]

export function AlertDrawer({
  alert,
  currentIndex = -1,
  totalOnPage = 0,
  onPrev,
  onNext,
  onClose,
  onSaveStatus,
}: AlertDrawerProps) {
  const [statut, setStatut] = useState<BackendAuditStatus>('À vérifier')
  const [motif, setMotif] = useState<string>(JUSTIFIED_MOTIFS[0])
  const [commentaire, setCommentaire] = useState<string>('')
  const [saving, setSaving] = useState(false)
  const [savedFlag, setSavedFlag] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const savedTimerRef = useRef<number | null>(null)

  const clearSavedTimer = () => {
    if (savedTimerRef.current !== null) {
      window.clearTimeout(savedTimerRef.current)
      savedTimerRef.current = null
    }
  }

  useEffect(() => {
    return () => clearSavedTimer()
  }, [])

  useEffect(() => {
    if (!alert) return
    clearSavedTimer()
    setStatut(alert.statut_audit === 'Conforme' ? 'À vérifier' : alert.statut_audit)
    setMotif(
      alert.motif_fp && (JUSTIFIED_MOTIFS as readonly string[]).includes(alert.motif_fp)
        ? alert.motif_fp
        : JUSTIFIED_MOTIFS[0],
    )
    setCommentaire(alert.commentaire || '')
    setSavedFlag(false)
    setError(null)
  }, [alert?.alert_id])

  const hasPrev = Boolean(onPrev && currentIndex > 0)
  const hasNext = Boolean(onNext && currentIndex >= 0 && currentIndex < totalOnPage - 1)

  useEffect(() => {
    if (!alert) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose()
        return
      }
      const target = e.target as HTMLElement | null
      const tag = target?.tagName
      const isEditing =
        tag === 'INPUT' ||
        tag === 'TEXTAREA' ||
        tag === 'SELECT' ||
        Boolean(target?.isContentEditable)
      if (isEditing) return

      if (e.key === 'ArrowDown' && hasNext && onNext) {
        e.preventDefault()
        onNext()
      } else if (e.key === 'ArrowUp' && hasPrev && onPrev) {
        e.preventDefault()
        onPrev()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [alert, hasPrev, hasNext, onPrev, onNext, onClose])

  if (!alert) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    clearSavedTimer()
    setSaving(true)
    setError(null)
    setSavedFlag(false)
    try {
      await onSaveStatus(alert.alert_id, {
        statut,
        motif_fp: statut === 'Faux positif' ? motif : null,
        commentaire,
      })
      setSavedFlag(true)
      savedTimerRef.current = window.setTimeout(() => {
        setSavedFlag(false)
        savedTimerRef.current = null
      }, 1500)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Erreur lors de la sauvegarde.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-zinc-950/15" onClick={onClose} />

      <aside className="relative z-10 flex h-full w-full max-w-[440px] flex-col border-l border-zinc-200 bg-white">
        {/* Header */}
        <div className="flex items-start justify-between gap-2 border-b border-zinc-200 px-5 py-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${criticalityDotColor(alert.criticite)}`}
              />
              <span className="truncate font-mono text-xs font-medium text-zinc-500 tabular-nums">
                {alert.id_ecriture}
              </span>
              {alert.is_closing_period && (
                <span className="rounded border border-zinc-200 px-1.5 py-0.5 text-[10px] font-medium text-zinc-600">
                  Clôture 20–31 déc.
                </span>
              )}
            </div>
            <div className="mt-1.5 font-mono text-2xl font-semibold tracking-tight text-zinc-950 tabular-nums">
              {formatCurrency(alert.montant)}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {totalOnPage > 0 && currentIndex >= 0 && (
              <>
                <span className="mr-1 font-mono text-[11px] text-zinc-400 tabular-nums">
                  {currentIndex + 1} / {totalOnPage}
                </span>
                <button
                  type="button"
                  disabled={!hasPrev}
                  onClick={onPrev}
                  title="Écriture précédente (↑)"
                  aria-label="Écriture précédente"
                  className="inline-flex h-7 w-7 items-center justify-center rounded border border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50 hover:text-zinc-950 disabled:opacity-35"
                >
                  <ChevronUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  disabled={!hasNext}
                  onClick={onNext}
                  title="Écriture suivante (↓)"
                  aria-label="Écriture suivante"
                  className="inline-flex h-7 w-7 items-center justify-center rounded border border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50 hover:text-zinc-950 disabled:opacity-35"
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </button>
              </>
            )}
            <button
              type="button"
              onClick={onClose}
              title="Fermer (Échap)"
              aria-label="Fermer"
              className="ml-1 inline-flex h-7 w-7 items-center justify-center rounded text-zinc-400 hover:bg-zinc-100 hover:text-zinc-950"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {/* Score decomposition */}
          <div className="space-y-3 border-b border-zinc-200 pb-4">
            <div className="flex items-baseline justify-between">
              <span className="text-xs font-medium text-zinc-500">Indice de risque</span>
              <span className="font-mono text-sm font-semibold text-zinc-950 tabular-nums">
                {alert.score_risque.toFixed(1)} / 100
              </span>
            </div>

            <div className="space-y-2">
              <div>
                <div className="mb-1 flex justify-between text-[11px]">
                  <span className="text-zinc-600">Écart comportemental</span>
                  <span className="font-mono text-zinc-900 tabular-nums">
                    {alert.score_ml.toFixed(0)} / 100
                  </span>
                </div>
                <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-100">
                  <div
                    className="h-full bg-zinc-900"
                    style={{ width: `${Math.min(100, alert.score_ml)}%` }}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex justify-between text-[11px]">
                  <span className="text-zinc-600">Points de contrôle</span>
                  <span className="font-mono text-zinc-900 tabular-nums">
                    {alert.score_regles.toFixed(0)} / 100
                  </span>
                </div>
                <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-100">
                  <div
                    className="h-full bg-amber-600"
                    style={{ width: `${Math.min(100, alert.score_regles)}%` }}
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Concise triggered signals */}
          <div className="border-b border-zinc-200 pb-4">
            <div className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-500">
              Signaux relevés
            </div>
            <ul className="space-y-1.5 text-xs text-zinc-800">
              {cleanSignalsList(alert.explications).map((exp, idx) => (
                <li key={idx} className="flex items-start gap-2 leading-snug">
                  <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-zinc-400" />
                  <span>{exp}</span>
                </li>
              ))}
            </ul>
          </div>

          {/* 2-col metadata */}
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
            <div>
              <dt className="text-[11px] text-zinc-500">Fournisseur</dt>
              <dd className="mt-0.5 font-mono font-medium text-zinc-950">
                {alert.fournisseur}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-zinc-500">Utilisateur</dt>
              <dd className="mt-0.5 font-mono font-medium text-zinc-950">
                {displayUser(alert.utilisateur)}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-zinc-500">Opération</dt>
              <dd className="mt-0.5 font-medium text-zinc-900">{alert.operation}</dd>
            </div>
            <div>
              <dt className="text-[11px] text-zinc-500">Date UTC</dt>
              <dd className="mt-0.5 font-mono text-zinc-900 tabular-nums">
                {formatShortDateTime(alert.date_saisie)}
              </dd>
            </div>
            <div className="col-span-2">
              <dt className="text-[11px] text-zinc-500">Catégorie</dt>
              <dd className="mt-0.5 text-zinc-900">{alert.categorie}</dd>
            </div>
          </dl>
        </div>

        {/* Sticky bottom audit actions */}
        <form
          onSubmit={handleSubmit}
          className="border-t border-zinc-200 bg-[#FAFAFA] px-5 py-3.5"
        >
          <div className="grid grid-cols-3 gap-1.5">
            {AUDIT_ACTIONS.map((opt) => {
              const active = statut === opt.value
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setStatut(opt.value)}
                  className={`rounded border px-2 py-1.5 text-xs font-medium transition ${
                    active
                      ? opt.value === 'Anomalie confirmée'
                        ? 'border-[#DC2626] bg-[#DC2626] text-white'
                        : opt.value === 'Faux positif'
                          ? 'border-[#059669] bg-[#059669] text-white'
                          : 'border-zinc-950 bg-zinc-950 text-white'
                      : 'border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50'
                  }`}
                >
                  {opt.label}
                </button>
              )
            })}
          </div>

          {statut === 'Faux positif' && (
            <select
              value={motif}
              onChange={(e) => setMotif(e.target.value)}
              className="mt-2.5 block h-8 w-full rounded border border-zinc-200 bg-white px-2.5 text-xs text-zinc-900 focus:border-zinc-950 focus:outline-none"
            >
              {JUSTIFIED_MOTIFS.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          )}

          <div className="mt-2.5 flex items-center gap-2">
            <input
              type="text"
              value={commentaire}
              onChange={(e) => setCommentaire(e.target.value)}
              placeholder="Note d'audit..."
              className="h-8 flex-1 rounded border border-zinc-200 bg-white px-2.5 text-xs text-zinc-900 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none"
            />
            <button
              type="submit"
              disabled={saving}
              className={`h-8 min-w-[104px] rounded px-3.5 text-xs font-medium text-white transition disabled:opacity-40 ${
                savedFlag
                  ? 'bg-[#059669]'
                  : 'bg-zinc-950 hover:bg-zinc-800'
              }`}
            >
              {saving ? '...' : savedFlag ? 'Enregistré ✓' : 'Enregistrer'}
            </button>
          </div>

          {error && (
            <div className="mt-2 text-[11px] text-[#DC2626]">{error}</div>
          )}
        </form>
      </aside>
    </div>
  )
}
