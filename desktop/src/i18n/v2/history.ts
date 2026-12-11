/**
 * WP5 strings: History pane, per-revision actions, docked comparison tray, and
 * DocumentStrip revision export popover.
 *
 * Korean values carry no Latin letters outside allowed tokens, no particles
 * glued to placeholders, no exclamation marks, and never the word `결재`.
 */
import { defineStrings } from "./index.ts";

export const H = defineStrings("history", {
  wp5_history_aria: { ko: "수정본 기록", en: "Revision history" },
  wp5_history_none: { ko: "수정본 없음", en: "No revisions" },
  wp5_history_revision: { ko: "수정본 {0}", en: "Revision {0}" },
  wp5_history_source: { ko: "원본", en: "Original" },
  wp5_history_current: { ko: "현재", en: "Current" },
  wp5_history_revert_tag: { ko: "되돌리기", en: "Revert" },
  wp5_history_ops: { ko: "변경 {0}건", en: "{0} changes" },

  // Inline actions
  wp5_action_compare: { ko: "비교", en: "Compare" },
  wp5_action_export: { ko: "내보내기", en: "Export" },
  wp5_action_revert: { ko: "되돌리기", en: "Propose revert" },
  wp5_action_reverting: { ko: "되돌리기 준비 중", en: "Preparing revert" },
  wp5_action_export_prev: { ko: "수정본 {0} 내보내기", en: "Export Revision {0}" },
  wp5_action_details: { ko: "자세히", en: "Details" },

  // Receipt / non-invertible notes
  wp5_receipt_loading: { ko: "승인 기록을 불러오는 중", en: "Loading receipt" },
  wp5_receipt_failed: { ko: "승인 기록을 읽지 못했습니다", en: "Could not read receipt" },
  wp5_check_verified: { ko: "검증 통과", en: "Checks passed" },
  wp5_check_attention: { ko: "확인 필요", en: "Needs review" },
  wp5_noninvertible_note: {
    ko: "안내문 삭제 작업 {0}건은 되돌릴 수 없습니다. 이전 수정본을 내보내세요.",
    en: "Cannot revert {0} guide-deletion step(s). Export the prior revision instead.",
  },
  wp5_noninvertible_no_prev: {
    ko: "안내문 삭제 작업 {0}건은 되돌릴 수 없습니다.",
    en: "Cannot revert {0} guide-deletion step(s).",
  },

  // Technical detail labels
  wp5_detail_run_id: { ko: "실행 식별자", en: "Run ID" },
  wp5_detail_plan_id: { ko: "계획 식별자", en: "Plan ID" },
  wp5_detail_plan_hash: { ko: "제안 검증값", en: "Proposal hash" },
  wp5_detail_file_hash: { ko: "파일 검증값", en: "File hash" },
  wp5_detail_approver: { ko: "승인 기록", en: "Approver" },
  wp5_detail_base_run: { ko: "기준 실행", en: "Base run" },
  wp5_detail_reverses_run: { ko: "되돌린 실행", en: "Reverses run" },

  // Docked comparison tray
  wp5_compare_title: { ko: "수정본 비교", en: "Compare revisions" },
  wp5_compare_base_label: { ko: "기준 수정본", en: "Base revision" },
  wp5_compare_target_label: { ko: "대상 수정본", en: "Target revision" },
  wp5_compare_base_prefix: { ko: "기준: {0}", en: "Base: {0}" },
  wp5_compare_target_prefix: { ko: "대상: {0}", en: "Target: {0}" },
  wp5_compare_close: { ko: "비교 창 닫기", en: "Close comparison" },
  wp5_compare_loading: { ko: "수정본 차이를 계산하는 중", en: "Comparing revisions" },
  wp5_compare_same: { ko: "선택한 두 수정본의 본문이 같습니다", en: "The selected revisions have identical text" },
  wp5_compare_changed_count: { ko: "변경 {0}건", en: "{0} changed" },
  wp5_compare_paragraph: { ko: "문단 {0}", en: "Paragraph {0}" },
  wp5_compare_empty: { ko: "비어 있음", en: "Empty" },
  wp5_compare_regions_equal: { ko: "영역 일치", en: "Regions equal" },
  wp5_compare_regions_compared: { ko: "비교 영역 수", en: "Regions compared" },
  wp5_compare_normalizer: { ko: "정규화 방식", en: "Normalizer" },
  wp5_compare_yes: { ko: "일치", en: "Yes" },
  wp5_compare_no: { ko: "다름", en: "No" },
  wp5_compare_unknown: { ko: "확인 불가", en: "Unknown" },

  // DocumentStrip export popover & commands
  wp5_strip_export_picker: { ko: "내보낼 수정본 선택", en: "Choose revision to export" },
  wp5_strip_export_menu_aria: { ko: "내보낼 수정본 목록", en: "Revisions to export" },
  wp5_cmd_export_current: { ko: "현재 수정본 내보내기", en: "Export current revision" },
});
