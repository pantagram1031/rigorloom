/**
 * History pane and Compare/Details drawer strings for editor v2.
 * Follows J1 §3 copy rules: no `결재`, no `영수증` (`검증 기록`), no translationese,
 * no particles glued to placeholders, no disallowed Latin letters in Korean.
 */
import { defineStrings } from "./index.ts";

export const H = defineStrings("history", {
  hist_aria: { ko: "수정본 기록", en: "Revision history" },
  hist_none: { ko: "수정본 없음", en: "No revisions" },
  hist_source: { ko: "원본", en: "Original" },
  hist_source_initial: { ko: "최초 문서", en: "Initial" },
  hist_revision: { ko: "수정본 {0}", en: "Revision {0}" },
  hist_current: { ko: "현재", en: "Current" },
  hist_revert: { ko: "되돌리기", en: "Revert" },
  hist_changes_count: { ko: "변경 {0}건", en: "{0} changes" },

  hist_action_compare: { ko: "비교", en: "Compare" },
  hist_action_restore: { ko: "복원", en: "Restore" },
  hist_action_restoring: { ko: "복원 준비 중", en: "Restoring" },
  hist_action_export: { ko: "내보내기", en: "Export" },
  hist_action_exporting: { ko: "내보내는 중", en: "Exporting" },
  hist_action_details: { ko: "상세", en: "Details" },
  hist_action_propose_restore: { ko: "복원 제안", en: "Propose Restore" },
  hist_action_export_revision: { ko: "수정본 {0} 내보내기", en: "Export Revision {0}" },

  hist_noninvertible_notice: {
    ko: "안내문 삭제 {0}건 포함 · 자동 복원 불가",
    en: "Includes {0} guide deletion(s) · Automatic restore blocked",
  },
  hist_noninvertible_short: {
    ko: "안내문 삭제 포함 · 복원 불가",
    en: "Contains guide deletions · Restore blocked",
  },

  hist_drawer_compare_title: { ko: "수정본 {0} · 비교", en: "Revision {0} · Compare" },
  hist_drawer_details_title: { ko: "수정본 {0} · 상세", en: "Revision {0} · Details" },
  hist_drawer_mode_aria: { ko: "보기 전환", en: "Drawer view" },
  hist_tab_compare: { ko: "비교", en: "Compare" },
  hist_tab_details: { ko: "상세", en: "Details" },

  hist_compare_base: { ko: "기준", en: "Base" },
  hist_compare_target: { ko: "대상", en: "Target" },
  hist_compare_loading: { ko: "비교 불러오는 중", en: "Loading comparison" },
  hist_compare_same: { ko: "같은 수정본 선택됨", en: "Same revision selected" },
  hist_compare_no_diff: { ko: "문단 변경 없음", en: "No paragraph changes" },
  hist_compare_changed: { ko: "문단 {0}건 변경", en: "{0} paragraphs changed" },
  hist_compare_para: { ko: "문단 {0}", en: "Paragraph {0}" },
  hist_compare_before: { ko: "이전", en: "Before" },
  hist_compare_after: { ko: "이후", en: "After" },
  hist_compare_regions_match: { ko: "영역 일치 ({0}건)", en: "Regions match ({0})" },
  hist_compare_regions_diff: { ko: "영역 차이 있음 ({0}건)", en: "Regions differ ({0})" },
  hist_compare_regions_none: { ko: "비교 영역 없음", en: "No regions compared" },
  hist_compare_normalizer: { ko: "정규화", en: "Normalizer" },
  hist_compare_more: { ko: "외 {0}건 더 있음", en: "{0} more changes" },
  hist_error_compare: { ko: "비교 정보를 불러오지 못함", en: "Could not load comparison" },

  hist_receipt_section: { ko: "검증 기록 상세", en: "Receipt details" },
  hist_receipt_verified: { ko: "검증 기록 일치", en: "Verified receipt" },
  hist_receipt_failed: { ko: "검증 기록 불일치", en: "Receipt mismatch" },
  hist_receipt_pending: { ko: "검증 확인 중", en: "Checking receipt" },
  hist_receipt_unavailable: { ko: "검증 기록 없음", en: "Receipt unavailable" },

  hist_meta_run_id: { ko: "실행 번호", en: "Run ID" },
  hist_meta_plan_id: { ko: "계획 번호", en: "Plan ID" },
  hist_meta_plan_hash: { ko: "계획 해시", en: "Plan hash" },
  hist_meta_file_hash: { ko: "파일 해시", en: "File hash" },
  hist_meta_approval_method: { ko: "승인 방식", en: "Approval method" },
  hist_meta_approved_at: { ko: "승인 시각", en: "Approved at" },
  hist_meta_applied_at: { ko: "적용 시각", en: "Applied at" },
  hist_meta_approver: { ko: "승인 기록", en: "Approval record" },
  hist_meta_base_run: { ko: "이전 실행 번호", en: "Base run ID" },
  hist_meta_reversed_run: { ko: "되돌린 실행 번호", en: "Reversed run ID" },
  hist_meta_provenance: { ko: "출처 및 검증", en: "Provenance" },
  hist_meta_region_status: { ko: "영역 검증", en: "Region check" },
});
