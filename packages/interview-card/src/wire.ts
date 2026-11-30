export type RejectionReason = 'wrong_framing' | 'missing_option' | 'dont_care' | 'not_sure' | 'not_applicable' | 'other';
export type TokenType = 'input' | 'cached_input' | 'output';
export type BranchDisposition = 'expanded' | 'no_follow_up' | 'depth_boundary' | 'target_boundary' | 'budget_boundary' | 'audit_added';

export interface QuestionV1 {
  readonly id: string;
  readonly version: string;
  readonly topic: string;
  readonly text: string;
  readonly why: string;
  readonly options: readonly { readonly id: string; readonly label: string }[];
  readonly requires: readonly { readonly question_id: string; readonly option_id: string }[];
  readonly sources: readonly string[];
  readonly priority: 1 | 2 | 3 | 4 | 5;
}

export interface InterviewPacketV1 {
  readonly schema_version: 1;
  readonly packet_id: string;
  readonly questions: readonly QuestionV1[];
  readonly exploration: {
    readonly settings: {
      readonly depth: number;
      readonly target_questions: number;
      readonly max_questions: number;
      readonly max_requests: number;
      readonly timeout_seconds: number;
      readonly token_targets: Readonly<Partial<Record<TokenType, number>>>;
    };
    readonly stop_reason: 'frontier_closed' | 'target_reached' | 'budget_limit';
    readonly audit_status: 'provider_audited' | 'local_validated';
    readonly branches: readonly { readonly question_id: string; readonly option_id: string; readonly disposition: BranchDisposition }[];
    readonly budget_reasons: readonly (
      { readonly kind: 'request_limit' | 'time_limit' | 'question_limit' | 'output_limit' } |
      { readonly kind: 'token_target' | 'usage_unavailable'; readonly token_type: TokenType }
    )[];
    readonly requests_started: number;
    readonly reported_tokens: Readonly<Record<TokenType, number | null>>;
    readonly missing_usage_attempts: Readonly<Record<TokenType, number>>;
  };
}

export type AnswerV1 = {
  readonly schema_version: 1;
  readonly question_id: string;
  readonly question_version: string;
  readonly method: 'tap' | 'keyboard' | 'swipe';
} & (
  { readonly option_id: string; readonly rejection_reason?: never; readonly response_text?: never } |
  { readonly option_id: 'none_fit'; readonly rejection_reason: RejectionReason; readonly response_text?: string }
);
