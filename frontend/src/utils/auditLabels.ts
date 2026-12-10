import type { BackendAuditStatus, Criticality } from '../types'

export const JUSTIFIED_MOTIFS = [
  'Commande récurrente',
  'Opération de clôture',
  'Achat exceptionnel validé',
  'Décalage horaire filiale',
  'Autre',
] as const

export const CONTROL_SETTINGS = [
  { label: 'Seuil de matérialité', value: '500 €' },
  { label: 'Seuil doublon renforcé', value: '2 000 €' },
  { label: 'Fenêtre doublon', value: '48 h' },
  { label: 'Suivi période de clôture', value: '20–31 déc.' },
] as const

export function pluralize(count: number, singular: string, plural: string): string {
  return count <= 1 ? singular : plural
}

export function displayUser(user: string | null | undefined): string {
  if (!user || user === 'NONE' || user === 'UNKNOWN') {
    return 'Non renseigné'
  }
  return user
}

export function displayAuditStatus(status: BackendAuditStatus): string {
  switch (status) {
    case 'À vérifier':
      return 'À examiner'
    case 'Faux positif':
      return 'Écart justifié'
    case 'Anomalie confirmée':
      return 'Anomalie avérée'
    case 'Conforme':
      return 'Conforme'
  }
}

export function shortRuleTag(label: string): string {
  const lower = label.toLowerCase()
  if (lower.includes('doublon')) return 'Doublon 48h'
  if (lower.includes('horaire') || lower.includes('habitude')) return 'Horaire atypique'
  if (lower.includes('fractionnement') || lower.includes('seuil')) return 'Seuil approbation'
  if (lower.includes('nouveau fournisseur')) return 'Nouveau tiers élevé'
  if (lower.includes('ml pure') || lower.includes('comportemental')) {
    return 'Écart comportemental'
  }
  return label
}

function normalizeFrenchAmountsInText(text: string): string {
  // Convert English-formatted amounts like 69,711.00 € or 25,709 € into 69 711,00 €
  return text.replace(
    /(\d{1,3}(?:,\d{3})+)(?:\.(\d{2}))?\s*€/g,
    (_m, intPart: string, decPart?: string) => {
      const frInt = intPart.replace(/,/g, '\u00a0')
      return decPart ? `${frInt},${decPart} €` : `${frInt} €`
    },
  )
}

export function sanitizeAuditSignal(text: string): string {
  const cleaned = text
    .replace(/\(absent de l'historique d'entraînement Train\)/gi, '(absent du référentiel tiers)')
    .replace(/par rapport à l'historique d'entraînement/gi, 'par rapport au référentiel')
    .replace(/inconnu de l'historique d'entraînement/gi, 'absent du référentiel')
    .replace(/vs moyenne Train \(z = [^)]+\)/gi, 'vs moyenne habituelle')
    .replace(/,\s*z = [+\-0-9.]+/gi, '')
    .replace(/95e percentile Train/gi, 'seuil de référence (95e centile)')
    .replace(/P95 Train/gi, 'seuil de référence')
    .replace(/plage habituelle Train/gi, 'plage horaire habituelle')
    .replace(/écritures Train/gi, 'écritures historiques')
    .replace(/Déviation statistique sur « ([^»]+) » \([^)]+\)/gi, 'Écart comportemental sur « $1 »')
    .replace(/dans l'historique ERP/gi, 'dans le grand livre')

  return normalizeFrenchAmountsInText(cleaned)
}

export function cleanSignalsList(explications: string[]): string[] {
  const sanitized = explications.map(sanitizeAuditSignal)
  const hasNewVendorSignal = sanitized.some(
    (s) =>
      s.toLowerCase().includes('nouveau fournisseur') ||
      s.toLowerCase().includes('fournisseur inédit'),
  )
  const hasReferenceThresholdRule = sanitized.some(
    (s) =>
      s.toLowerCase().includes('nouveau fournisseur') &&
      s.toLowerCase().includes('seuil de référence'),
  )

  const out: string[] = []
  const seen = new Set<string>()
  for (const s of sanitized) {
    const low = s.toLowerCase()
    if (hasNewVendorSignal && low.includes('vs moyenne')) continue
    if (
      hasReferenceThresholdRule &&
      low.startsWith('montant élevé (') &&
      low.includes('seuil de référence')
    ) {
      continue
    }
    if (hasNewVendorSignal && low.startsWith('fournisseur inédit') && out.length > 0) {
      continue
    }
    if (!seen.has(s)) {
      seen.add(s)
      out.push(s)
    }
  }
  return out
}

export function criticalityDotColor(level: Criticality): string {
  switch (level) {
    case 'Critique':
      return 'bg-[#DC2626]'
    case 'Élevé':
      return 'bg-[#D97706]'
    case 'Modéré':
      return 'bg-[#52525B]'
    case 'Normal':
      return 'bg-zinc-300'
  }
}

export function statusDotColor(status: BackendAuditStatus): string {
  switch (status) {
    case 'Anomalie confirmée':
      return 'bg-[#DC2626]'
    case 'Faux positif':
      return 'bg-[#059669]'
    case 'Conforme':
      return 'bg-[#059669]'
    case 'À vérifier':
      return 'bg-zinc-400'
  }
}
