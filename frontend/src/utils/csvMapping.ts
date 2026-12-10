export interface CsvInspection {
  headers: string[]
  sampleRow: Record<string, string>
  delimiter: string
}

export interface TargetFieldSpec {
  key: string
  label: string
  required: boolean
  defaultLabel?: string
}

export const TARGET_FIELDS: TargetFieldSpec[] = [
  { key: 'id_ecriture', label: 'N° Écriture / Pièce', required: true },
  { key: 'date_saisie', label: 'Date de saisie', required: true },
  { key: 'fournisseur', label: 'Fournisseur / Tiers', required: true },
  { key: 'montant', label: 'Montant', required: true },
  {
    key: 'utilisateur',
    label: 'Utilisateur',
    required: false,
    defaultLabel: 'Par défaut (Non renseigné)',
  },
  {
    key: 'operation',
    label: 'Opération',
    required: false,
    defaultLabel: 'Par défaut (Écriture comptable)',
  },
  {
    key: 'categorie',
    label: 'Catégorie',
    required: false,
    defaultLabel: 'Par défaut (Non classée)',
  },
]

const ALIASES: Record<string, string[]> = {
  id_ecriture: [
    'id_ecriture',
    'ecriture',
    'num_piece',
    'piece',
    'numero_piece',
    'ref',
    'reference',
    'id',
    'doc_id',
    'document',
    'invoice',
    'facture',
    'voucher',
    'belnr',
    'num',
    'numero',
  ],
  date_saisie: [
    'date_saisie',
    'date_piece',
    'date_comptable',
    'date',
    'posting_date',
    'timestamp',
    'created_at',
    'budat',
    'bldat',
    'time',
  ],
  fournisseur: [
    'fournisseur',
    'tiers',
    'vendor',
    'supplier',
    'compte_tiers',
    'nom_fournisseur',
    'partner',
    'lifnr',
    'beneficiaire',
    'payee',
  ],
  montant: [
    'montant',
    'amount',
    'debit',
    'credit',
    'total',
    'net',
    'montant_eur',
    'montant_ttc',
    'montant_ht',
    'value',
    'wrbtr',
    'dmbtr',
  ],
  utilisateur: [
    'utilisateur',
    'user',
    'compte',
    'operateur',
    'auteur',
    'created_by',
    'usnam',
    'resource',
  ],
  operation: [
    'operation',
    'type_operation',
    'libelle',
    'nature',
    'activite',
    'activity',
    'action',
    'blart',
  ],
  categorie: [
    'categorie',
    'category',
    'compte_general',
    'gl_account',
    'poste',
    'depense',
    'rubrique',
    'saknr',
  ],
}

function normalizeCol(name: string): string {
  return name
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
}

function parseCsvLine(line: string, delimiter: string): string[] {
  const result: string[] = []
  let current = ''
  let inQuotes = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        current += '"'
        i++
      } else {
        inQuotes = !inQuotes
      }
    } else if (ch === delimiter && !inQuotes) {
      result.push(current.trim())
      current = ''
    } else {
      current += ch
    }
  }
  result.push(current.trim())
  return result
}

function detectDelimiter(headerLine: string): string {
  const candidates = [',', ';', '\t', '|']
  let best = ','
  let bestCount = -1
  for (const delim of candidates) {
    const count = headerLine.split(delim).length - 1
    if (count > bestCount) {
      bestCount = count
      best = delim
    }
  }
  return best
}

export async function inspectCsvFile(file: File): Promise<CsvInspection> {
  const chunk = await file.slice(0, 32768).text()
  const clean = chunk.replace(/^\uFEFF/, '')
  const lines = clean
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)

  if (lines.length === 0) {
    return { headers: [], sampleRow: {}, delimiter: ',' }
  }

  const delimiter = detectDelimiter(lines[0])
  const headers = parseCsvLine(lines[0], delimiter).filter(Boolean)
  const sampleValues = lines.length > 1 ? parseCsvLine(lines[1], delimiter) : []
  const sampleRow: Record<string, string> = {}
  headers.forEach((h, idx) => {
    sampleRow[h] = sampleValues[idx] ?? ''
  })

  return { headers, sampleRow, delimiter }
}

export function hasExactStandardSchema(headers: string[]): boolean {
  const set = new Set(headers)
  return (
    set.has('id_ecriture') &&
    set.has('date_saisie') &&
    set.has('fournisseur') &&
    set.has('montant')
  )
}

export function autoDetectColumnMapping(headers: string[]): Record<string, string> {
  const mapping: Record<string, string> = {}
  const used = new Set<string>()
  const normalizedPairs = headers.map((h) => ({ raw: h, norm: normalizeCol(h) }))

  for (const field of TARGET_FIELDS) {
    const aliases = ALIASES[field.key] ?? [field.key]
    let matched: string | undefined

    // Exact normalized alias priority pass
    for (const alias of aliases) {
      const hit = normalizedPairs.find(
        (p) => !used.has(p.raw) && p.norm === alias,
      )
      if (hit) {
        matched = hit.raw
        break
      }
    }

    // Substring fallback pass if exact alias missed
    if (!matched) {
      for (const alias of aliases) {
        if (alias.length < 3) continue
        const hit = normalizedPairs.find(
          (p) =>
            !used.has(p.raw) &&
            (p.norm.includes(alias) || alias.includes(p.norm)),
        )
        if (hit) {
          matched = hit.raw
          break
        }
      }
    }

    if (matched) {
      mapping[field.key] = matched
      used.add(matched)
    } else if (!field.required) {
      mapping[field.key] = '__DEFAULT__'
    } else {
      mapping[field.key] = ''
    }
  }

  return mapping
}
