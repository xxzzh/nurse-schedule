export interface UserSafeInfo {
  id: number;
  employee_no: string;
  full_name: string;
  phone: string | null;
  role: 'NURSE' | 'HEAD_NURSE' | 'DIRECTOR';
  dept_id: number;
  dept_name: string;
}

export interface DemoAccount {
  employee_no: string;
  full_name: string;
  role: string;
  role_label: string;
  default_password: string;
}

export interface MySlotItem {
  slot_id: number;
  plan_id: number;
  shift_date: string;
  shift_code: 'D' | 'E' | 'N';
  shift_name: string;
  time_window: string;
  status: string;
  source_type: string;
  is_locked: boolean;
}

export interface MySwapRequestItem {
  id: number;
  target_slot_id: number;
  target_date: string;
  target_shift_code: string;
  target_shift_name: string;
  urgency_level: string;
  reason: string;
  status: string;
  review_comment: string | null;
  makeup_date: string | null;
  makeup_shift_name: string | null;
  created_at: string;
}

export interface MyLedgerResponse {
  balance_hours: number;
  total_credit_hours: number;
  total_debt_hours: number;
  entries: {
    id: number;
    change_hours: number;
    entry_type: string;
    remark: string | null;
    created_at: string | null;
  }[];
}

export interface NotificationItem {
  id: number;
  event_type: string;
  title: string;
  payload: Record<string, unknown>;
  delivery_status: string;
  acked_at: string | null;
  created_at: string;
}

export interface NurseProfileManageItem {
  user_id: number;
  employee_no: string;
  full_name: string;
  phone: string | null;
  age: number;
  years_of_service: number;
  nursing_level: 'N0' | 'N1' | 'N2' | 'N3' | 'N4';
  emergency_skill: number;
  workload_capacity: number;
  communication_skill: number;
  capability_score: number;
  can_mentor: boolean;
  is_pregnant: boolean;
  is_lactating: boolean;
  no_night_shift: boolean;
  is_recovery: boolean;
  recovery_until: string | null;
  is_float_pool: boolean;
  commute_minutes: number;
  recent_urgent_cover_cnt: number;
  ledger_balance_hours: number;
  care_tags: string[];
  head_nurse_notes: string | null;
}

export interface AuditDimensionScore {
  key: string;
  label: string;
  score: number;
  max_score: number;
  detail: string;
}

export interface AuditViolation {
  code: string;
  severity: 'ERROR' | 'WARNING' | 'INFO';
  category: string;
  message: string;
  shift_date: string | null;
  shift_code: string | null;
  nurse_id: number | null;
  nurse_name: string | null;
}

export interface NurseWellbeing {
  nurse_id: number;
  nurse_name: string;
  age: number;
  nursing_level: string;
  care_tags: string[];
  total_shifts: number;
  total_hours: number;
  day_shifts: number;
  evening_shifts: number;
  night_shifts: number;
  weekend_shifts: number;
  max_consecutive_days: number;
  fragmented_work_days: number;
  fragmented_rest_days: number;
  min_rest_hours: number | null;
  fatigue_index: number;
  fatigue_level: 'GREEN' | 'YELLOW' | 'RED';
  humanity_comment: string;
}

export interface AuditReport {
  is_valid: boolean;
  hard_violation_cnt: number;
  warning_cnt: number;
  humanity_score: number;
  grade: 'S' | 'A' | 'B' | 'C' | 'FAIL';
  dimension_scores: AuditDimensionScore[];
  violations: AuditViolation[];
  nurse_wellbeing: NurseWellbeing[];
  suggestions: string[];
}

export interface SchedulePlanSummary {
  id: number;
  plan_name: string;
  start_date: string;
  end_date: string;
  status: string;
  dept_version_hash: string;
  last_audit_score: number | null;
  last_audit_passed: boolean;
  published_at: string | null;
}

export interface PlanSlotManage {
  id: number;
  nurse_id: number;
  nurse_name: string;
  shift_date: string;
  shift_code: 'D' | 'E' | 'N';
  status: string;
  is_locked: boolean;
  source_type: string;
  version: number;
}

export interface PlanDetailResponse {
  plan: SchedulePlanSummary;
  slots: PlanSlotManage[];
  latest_audit: AuditReport | null;
}

export interface SwapCandidatePlan {
  plan_index: number;
  strategy_level: string;
  title: string;
  summary: string;
  alert_level: 'GREEN' | 'YELLOW' | 'RED';
  cover_nurse_id: number | null;
  cover_nurse_name: string | null;
  makeup_date: string | null;
  makeup_shift: string | null;
  perturbation_count: number;
  fairness_score: number;
  involved_nurse_ids: number[];
  mutations: {
    action: string;
    nurse_id: number;
    nurse_name: string;
    shift_date: string;
    shift_code: string;
    description: string;
  }[];
  warnings: string[];
}

export interface ManageSwapRequestItem {
  id: number;
  plan_id: number;
  applicant_id: number;
  applicant_name: string;
  target_slot_id: number;
  target_date: string | null;
  target_shift_code: string | null;
  target_shift_name: string;
  urgency_level: string;
  reason: string;
  voice_text?: string;
  status: string;
  is_snapshot_stale: boolean;
  candidate_plans: SwapCandidatePlan[];
  selected_plan_idx: number | null;
  review_comment: string | null;
  created_at: string | null;
}

export interface MutualSwapDryRunResult {
  dry_run: boolean;
  can_execute?: boolean;
  ok?: boolean;
  hard_errors?: string[];
  before_score: number;
  after_score: number;
  before_grade?: string;
  after_grade: string;
  swap_preview: {
    slot_id: number;
    shift_date: string;
    shift_code: string;
    shift_name: string;
    from_nurse_id: number;
    from_nurse_name: string;
    to_nurse_id: number;
    to_nurse_name: string;
  }[];
}

export interface MutualSwapRecommendation {
  swap_type: 'BLOCK_2DAY' | 'SINGLE_DAY';
  badge: string;
  title: string;
  detail: string;
  slot_ids: number[];
  swap_pairs: number[][] | null;
  before_score: number;
  after_score: number;
  after_grade: string;
  score_delta: number;
  same_shift: boolean;
}

export interface DispatchLogItem {
  id: number;
  recipient_name: string;
  recipient_phone: string | null;
  channel: 'WEBSOCKET' | 'SMS' | 'VOICE_CALL';
  event_type: string;
  title: string;
  payload: Record<string, unknown>;
  delivery_status: string;
  created_at: string | null;
}

export interface GovernanceOverview {
  dept_name: string;
  total_nurses: number;
  senior_n2_plus_count: number;
  mentor_count: number;
  float_pool_count: number;
  special_care_summary: {
    pregnant: number;
    lactating: number;
    no_night_shift: number;
    recovery: number;
    senior_age: number;
  };
  level_distribution: Record<string, number>;
  age_distribution: Record<string, number>;
  audit_logs: {
    id: number;
    actor_name: string;
    action: string;
    target_type: string;
    target_id: number | null;
    detail: Record<string, unknown>;
    created_at: string | null;
  }[];
}

