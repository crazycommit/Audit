export type Criticality = 'Critique' | 'Élevé' | 'Modéré' | 'Normal'

// Backend status keys preserved strictly for API compatibility
export type BackendAuditStatus =
  | 'À vérifier'
  | 'Faux positif'
  | 'Anomalie confirmée'
  | 'Conforme'

export interface AlertRecord {
  alert_id: string
  row_index: number
  id_ecriture: string
  fournisseur: string
  categorie: string
  type_doc: string
  operation: string
  date_saisie: string
  utilisateur: string
  montant: number
  score_ml: number
  score_regles: number
  score_risque: number
  criticite: Criticality
  is_alert: boolean
  is_closing_period: boolean
  regles_declenchees: string[]
  facteurs_ml: string[]
  explications: string[]
  statut_audit: BackendAuditStatus
  motif_fp: string | null
  commentaire: string
  etape_controle: string
  date_qualification: string | null
}

export interface KPIs {
  total_ecritures: number
  nb_alertes: number
  nb_critiques_elevees: number
  taux_alertes_pct: number
  montant_total_analyse: number
  montant_a_risque: number
  montant_critique_eleve: number
  montant_en_attente: number
  montant_justifie: number
  montant_avere: number
  repartition_criticite: Record<Criticality, number>
  nb_faux_positifs: number
  nb_anomalies_confirmees: number
  nb_a_verifier: number
  nb_qualifiees: number
}

export interface ScoreBin {
  tranche: string
  min: number
  max: number
  total: number
  alertes: number
}

export interface MotifCount {
  motif: string
  count: number
}

export interface FpReasonSummary {
  motif: string
  count: number
  montant: number
}

export interface TopVendor {
  fournisseur: string
  nb_alertes: number
  nb_critiques_elevees: number
  score_max: number
  score_moyen: number
  montant_risque: number
}

export interface BenfordDigit {
  digit: string
  actual_pct: number
  expected_pct: number
  deviation_pct: number
  count: number
}

export interface AccountingChecks {
  round_amounts_count: number
  round_amounts_total: number
  duplicate_refs_count: number
  weekend_manual_count: number
  closing_period_count: number
  closing_period_amount: number
}

export interface AuditEvent {
  id: number
  session_id: number
  alert_id: string
  id_ecriture: string
  fournisseur: string
  montant: number
  old_statut: BackendAuditStatus
  new_statut: BackendAuditStatus
  motif_fp: string | null
  commentaire: string
  changed_at: string
}

export interface SessionComparisonSnapshot {
  session_id: number
  filename: string
  total_ecritures: number
  nb_critiques_elevees: number
  montant_a_risque: number
  max_benford_deviation: number
}

export interface SessionComparison {
  base: SessionComparisonSnapshot
  target: SessionComparisonSnapshot
  deltas: {
    ecritures: number
    alertes_50: number
    montant_a_risque: number
    benford_max_pts: number
  }
  new_risky_vendors: {
    fournisseur: string
    nb_critiques_elevees: number
    montant_risque: number
  }[]
}

export interface ChartData {
  score_distribution: ScoreBin[]
  rules_breakdown: MotifCount[]
  fp_by_reason: FpReasonSummary[]
  top_vendors?: TopVendor[]
  benford_digits?: BenfordDigit[]
  accounting_checks?: AccountingChecks
}

export interface PaginatedAlerts {
  items: AlertRecord[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export type DistributionStatus =
  | 'stable'
  | 'variation_moderee'
  | 'variation_elevee'
  | 'non_applicable'

export interface ExternalScopeInfo {
  is_external_scope: boolean
  recalibrated_p95_eur?: number | null
}

export interface SessionSummary {
  session_id: number
  filename: string
  analyzed_at: string
  row_count: number
  alerts_50_plus: number
  alerts_30_plus: number
  qualified_count: number
  montant_risque: number
  is_external_scope: boolean
  distribution_status: DistributionStatus | null
  is_active: boolean
}

export interface SessionsResponse {
  sessions: SessionSummary[]
  active_session_id: number | null
}

export interface AnalysisResponse {
  session_id?: number | null
  filename: string | null
  analyzed_at?: string
  distribution_status?: DistributionStatus
  external_scope?: ExternalScopeInfo
  kpis: KPIs
  charts: ChartData
  alerts: PaginatedAlerts
}

export interface HealthResponse {
  status: string
  model_loaded: boolean
  active_session_filename: string | null
  active_session_rows: number
}
