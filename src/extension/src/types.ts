/**
 * Shared API wire contract matching src/backend/schemas.py and MIS M1-M3 types.
 */

export type Modality = "text" | "image";

export type SignalSource =
  | "observed_signal"
  | "external_reference"
  | "inference";

export type TrackName = "ai_text" | "fraud_risk" | "image_provenance";

export type TrackStatus = "completed" | "inconclusive";

export type SignalDirection = "higher" | "lower" | "none";

export type RequestStatus =
  | "pending"
  | "completed"
  | "inconclusive"
  | "failed"
  | "cancelled";

export interface AnalyzeRequest {
  req_id: string;
  session_id?: string;
  modality: Modality;
  payload: string;
  page_hostname?: string | null;
  consent_external_synthid?: boolean;
}

export interface Signal {
  signal_id: string;
  source: SignalSource;
  locator: string;
  summary: string;
}

export interface TrackAssessment {
  track: TrackName;
  status: TrackStatus;
  direction: SignalDirection;
  summary_label: string;
  calibrated_score?: number | null;
  uncertainty: string;
  false_positive_warning?: string | null;
  signals: Signal[];
  limitations: string[];
  verification_steps: string[];
}

export interface AnalyzeResponse {
  req_id: string;
  session_id?: string | null;
  status: RequestStatus;
  summary_label: string;
  uncertainty: string;
  tracks: TrackAssessment[];
  signals: Signal[];
  limitations: string[];
  verification_steps: string[];
  disclosure?: string | null;
}

export interface RejectionReason {
  code: string;
  message: string;
}

export type BridgeResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: RejectionReason; httpStatus?: number };

export interface HealthResponse {
  status: string;
}

export interface RequestKey {
  req_id: string;
  session_id: string;
}

export interface ConsentOptions {
  /** Fraud Option A: optional bare hostname only (never full URL/query). Default: false. */
  include_page_hostname: boolean;
  /** FR8 external SynthID watermark check (images only). Default: false. */
  consent_external_synthid: boolean;
}

export interface ConsentPreview {
  req_id: string;
  session_id: string;
  modality: Modality;
  recipient: string;
  external_route_eligible: boolean;
  include_page_hostname: boolean;
  page_hostname: string | null;
  consent_external_synthid: boolean;
  retention_notice: string;
  recall_limit_notice: string;
}

export type CardStatus = "idle" | RequestStatus | "rejected";

export interface CardViewState {
  activeKey: RequestKey | null;
  status: CardStatus;
  response: AnalyzeResponse | null;
  rejection: RejectionReason | null;
  /** Local cancellation markers ("<session_id>:<req_id>") enforcing INV3 post-cancel suppression. */
  cancelledKeys: ReadonlySet<string>;
}
