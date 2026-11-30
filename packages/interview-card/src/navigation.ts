import type { AnswerV1, InterviewPacketV1, QuestionV1, RejectionReason } from './wire.js';

export interface InterviewState {
  readonly packetId: string;
  readonly answers: readonly AnswerV1[];
  readonly currentQuestionId: string | null;
}

export interface InterviewNavigation {
  readonly question: QuestionV1 | null;
  readonly currentAnswer: AnswerV1 | null;
  readonly canBack: boolean;
  readonly canForward: boolean;
  back(): InterviewState;
  forward(): InterviewState;
  record(answer: AnswerV1): InterviewState;
}

const reasons: readonly RejectionReason[] = [
  'wrong_framing', 'missing_option', 'dont_care', 'not_sure', 'not_applicable', 'other',
];

function normalize(question: QuestionV1, answer: AnswerV1): AnswerV1 | null {
  if (answer.schema_version !== 1 || answer.question_id !== question.id || answer.question_version !== question.version ||
      !['tap', 'keyboard', 'swipe'].includes(answer.method)) return null;
  if (answer.option_id !== 'none_fit') {
    return answer.rejection_reason === undefined && answer.response_text === undefined &&
      question.options.some(option => option.id === answer.option_id) ? answer : null;
  }
  if (!answer.rejection_reason || !reasons.includes(answer.rejection_reason) ||
      (answer.response_text !== undefined && typeof answer.response_text !== 'string')) return null;
  const text = answer.response_text?.trim();
  if ((text?.length ?? 0) > 2000 || (answer.rejection_reason === 'other' && !text)) return null;
  return text === answer.response_text ? answer : { ...answer, response_text: text };
}

function choice(answer: AnswerV1) {
  const reason = answer.rejection_reason;
  return answer.option_id === 'none_fit' && (reason === 'not_sure' || reason === 'dont_care') ? reason : answer.option_id;
}

function reconcile(packet: InterviewPacketV1, answers: readonly AnswerV1[]) {
  const saved = new Map(answers.map(answer => [answer.question_id, answer]));
  const active = new Map<string, AnswerV1>();
  const route: QuestionV1[] = [];
  for (const question of packet.questions) {
    const eligible = question.requires.every(({ question_id, option_id }) => {
      const parent = active.get(question_id);
      return parent && choice(parent) === option_id;
    });
    if (!eligible) continue;
    route.push(question);
    const answer = saved.get(question.id);
    const valid = answer && normalize(question, answer);
    if (valid) active.set(question.id, valid);
  }
  return { route, active };
}

export function startInterview(packet: InterviewPacketV1, savedAnswers: readonly AnswerV1[] = []): InterviewState {
  const { active, route } = reconcile(packet, savedAnswers);
  return { packetId: packet.packet_id, answers: [...active.values()],
    currentQuestionId: route.find(question => !active.has(question.id))?.id ?? null };
}

export function interviewNavigation(packet: InterviewPacketV1, state: InterviewState): InterviewNavigation {
  if (packet.packet_id !== state.packetId) throw new Error('Start a new interview before navigating a different packet');
  const { active, route } = reconcile(packet, state.answers);
  const index = state.currentQuestionId === null ? route.length :
    route.findIndex(question => question.id === state.currentQuestionId);
  const question = route[index] ?? null;
  const currentAnswer = question ? active.get(question.id) ?? null : null;
  const canBack = index > 0;
  const canForward = currentAnswer !== null;
  return {
    question, currentAnswer, canBack, canForward,
    back: () => canBack ? { ...state, currentQuestionId: route[index - 1].id } : state,
    forward: () => canForward ? { ...state, currentQuestionId: route[index + 1]?.id ?? null } : state,
    record(answer) {
      const valid = question && normalize(question, answer);
      if (!valid) return state;
      const next = reconcile(packet, [...active.values(), valid]);
      return { ...state, answers: [...next.active.values()] };
    },
  };
}
