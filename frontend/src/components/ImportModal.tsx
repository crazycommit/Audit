import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Upload, X } from 'lucide-react'
import {
  TARGET_FIELDS,
  autoDetectColumnMapping,
  hasExactStandardSchema,
  inspectCsvFile,
  type CsvInspection,
} from '../utils/csvMapping'

interface ImportModalProps {
  open: boolean
  loading: boolean
  error: string | null
  initialFile?: File | null
  onClose: () => void
  onUploadFile: (
    file: File,
    columnMapping?: Record<string, string>,
  ) => Promise<void>
  onUseSample: () => Promise<void>
}

export function ImportModal({
  open,
  loading,
  error,
  initialFile,
  onClose,
  onUploadFile,
  onUseSample,
}: ImportModalProps) {
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [pendingFile, setPendingFile] = useState<File | null>(null)
  const [inspection, setInspection] = useState<CsvInspection | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [localError, setLocalError] = useState<string | null>(null)

  const processSelectedFile = async (file: File) => {
    setLocalError(null)
    try {
      const info = await inspectCsvFile(file)
      if (info.headers.length === 0) {
        setLocalError("Le fichier CSV semble vide ou illisible.")
        return
      }
      if (hasExactStandardSchema(info.headers)) {
        setPendingFile(null)
        setInspection(null)
        await onUploadFile(file)
        return
      }
      setPendingFile(file)
      setInspection(info)
      setMapping(autoDetectColumnMapping(info.headers))
    } catch {
      setLocalError("Impossible de lire l'en-tête du fichier CSV.")
    }
  }

  useEffect(() => {
    if (!open) {
      setPendingFile(null)
      setInspection(null)
      setMapping({})
      setLocalError(null)
      return
    }
    if (initialFile) {
      void processSelectedFile(initialFile)
    }
  }, [open, initialFile])

  if (!open) return null

  const requiredMissing = TARGET_FIELDS.some(
    (f) => f.required && !mapping[f.key],
  )

  const handleConfirmMapping = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!pendingFile || requiredMissing) return
    await onUploadFile(pendingFile, mapping)
  }

  const resetFile = () => {
    setPendingFile(null)
    setInspection(null)
    setMapping({})
    setLocalError(null)
  }

  const activeError = localError || error

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-zinc-950/20" onClick={onClose} />
      <div
        className={`relative z-10 w-full rounded-md border border-zinc-200 bg-white p-5 ${
          inspection ? 'max-w-[560px]' : 'max-w-[460px]'
        }`}
      >
        <div className="flex items-center justify-between border-b border-zinc-200 pb-3">
          <h2 className="text-sm font-semibold text-zinc-950">
            {inspection
              ? 'Correspondance des colonnes'
              : 'Importer un grand livre (CSV)'}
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

        {!inspection ? (
          <>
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
                if (f) void processSelectedFile(f)
              }}
              onClick={() => inputRef.current?.click()}
              className={`mt-4 flex cursor-pointer flex-col items-center justify-center rounded border border-dashed px-4 py-9 text-center transition ${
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
                  if (f) void processSelectedFile(f)
                  e.target.value = ''
                }}
              />
              <Upload className="h-4 w-4 text-zinc-500" />
              <span className="mt-2 text-xs font-medium text-zinc-900">
                {loading
                  ? 'Analyse en cours...'
                  : 'Déposer un fichier CSV ou parcourir'}
              </span>
              <span className="mt-1 font-mono text-[11px] text-zinc-500">
                Tous formats CSV comptables (, ou ;)
              </span>
            </div>

            {activeError && (
              <div className="mt-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                {activeError}
              </div>
            )}

            <div className="mt-4 flex items-center justify-between border-t border-zinc-200 pt-3">
              <button
                type="button"
                disabled={loading}
                onClick={() => void onUseSample()}
                className="text-xs font-medium text-zinc-600 underline decoration-zinc-300 underline-offset-4 hover:text-zinc-950 disabled:opacity-40"
              >
                Utiliser un fichier d'exemple
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
              >
                Annuler
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={handleConfirmMapping} className="mt-4 space-y-4">
            <div className="flex items-center justify-between rounded border border-zinc-200 bg-[#FAFAFA] px-3 py-2 text-xs">
              <span className="truncate font-mono font-medium text-zinc-900">
                {pendingFile?.name}
              </span>
              <span className="shrink-0 font-mono text-[11px] text-zinc-500 tabular-nums">
                {inspection.headers.length} colonnes · « {inspection.delimiter === '\t' ? 'TAB' : inspection.delimiter} »
              </span>
            </div>

            <div className="overflow-hidden rounded border border-zinc-200">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="h-8 border-b border-zinc-200 bg-[#FAFAFA] text-[11px] font-medium text-zinc-500">
                    <th className="px-3">Champ attendu</th>
                    <th className="px-3">Colonne du CSV</th>
                    <th className="px-3">Aperçu</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200">
                  {TARGET_FIELDS.map((field) => {
                    const selected = mapping[field.key] ?? ''
                    const previewVal =
                      selected && selected !== '__DEFAULT__'
                        ? inspection.sampleRow[selected] || '—'
                        : field.defaultLabel
                          ? field.defaultLabel.replace('Par défaut ', '')
                          : '—'

                    return (
                      <tr key={field.key} className="h-10">
                        <td className="whitespace-nowrap px-3 font-medium text-zinc-900">
                          {field.label}
                          {field.required && (
                            <span className="ml-0.5 text-[#DC2626]">*</span>
                          )}
                        </td>
                        <td className="px-3">
                          <select
                            value={selected}
                            onChange={(e) =>
                              setMapping((prev) => ({
                                ...prev,
                                [field.key]: e.target.value,
                              }))
                            }
                            className="h-7 w-full rounded border border-zinc-200 bg-white px-2 text-xs text-zinc-900 focus:border-zinc-950 focus:outline-none"
                          >
                            {field.required ? (
                              <option value="">Sélectionner...</option>
                            ) : (
                              <option value="__DEFAULT__">
                                {field.defaultLabel}
                              </option>
                            )}
                            {inspection.headers.map((h) => (
                              <option key={h} value={h}>
                                {h}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="max-w-[140px] truncate px-3 font-mono text-[11px] text-zinc-500">
                          {previewVal}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>

            {activeError && (
              <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                {activeError}
              </div>
            )}

            <div className="flex items-center justify-between border-t border-zinc-200 pt-3">
              <button
                type="button"
                onClick={resetFile}
                className="inline-flex items-center gap-1 text-xs font-medium text-zinc-600 hover:text-zinc-950"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Autre fichier
              </button>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
                >
                  Annuler
                </button>
                <button
                  type="submit"
                  disabled={loading || requiredMissing}
                  className="rounded bg-zinc-950 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-40"
                >
                  {loading ? 'Analyse...' : 'Analyser le fichier'}
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
