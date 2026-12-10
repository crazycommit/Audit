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

export interface ChartData {
  score_distribution: ScoreBin[]
  rules_breakdown: MotifCount[]
  fp_by_reason: FpReasonSummary[]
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

export interface AnalysisResponse {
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
