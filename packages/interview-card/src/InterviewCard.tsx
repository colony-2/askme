import { useId, useRef, useState } from 'react';
import type { Ref } from 'react';
import type { AnswerV1, QuestionV1 } from './wire.js';

export interface InterviewCardClassNames {
  root?: string;
  question?: string;
  answers?: string;
  answer?: (option: QuestionV1['options'][number], state: { selected: boolean; disabled: boolean }) => string | undefined;
}

export interface InterviewCardProps {
  question: QuestionV1 | null;
  onAnswer: (answer: AnswerV1) => void | Promise<void>;
  selectedOptionId?: string;
  disabled?: boolean;
  questionRef?: Ref<HTMLHeadingElement>;
  classNames?: InterviewCardClassNames;
}

function classes(hook: string, custom?: string) {
  return custom ? `${hook} ${custom}` : hook;
}

export function InterviewCard({ question, ...props }: InterviewCardProps) {
  if (!question) return null;
  return <QuestionCard key={JSON.stringify([question.id, question.version])} question={question} {...props} />;
}

function QuestionCard({ question, onAnswer, selectedOptionId, disabled, questionRef, classNames }:
  Omit<InterviewCardProps, 'question'> & { question: QuestionV1 }) {
  const headingId = useId();
  const saving = useRef(false);
  const [busy, setBusy] = useState(false);
  const blocked = Boolean(disabled || busy);

  async function submit(optionId: string, method: 'tap' | 'keyboard') {
    if (disabled || saving.current) return;
    saving.current = true;
    setBusy(true);
    try {
      await onAnswer({ schema_version: 1, question_id: question.id, question_version: question.version,
        option_id: optionId, method });
    } catch {
      return;
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  return <section className={classes('ask-interview', classNames?.root)} aria-labelledby={headingId}>
    <h2 id={headingId} tabIndex={-1} ref={questionRef}
      className={classes('ask-interview-question', classNames?.question)}>{question.text}</h2>
    <div role="group" aria-labelledby={headingId} aria-busy={busy}
      className={classes('ask-interview-answers', classNames?.answers)}>
      {question.options.map(option => {
        const selected = option.id === selectedOptionId;
        return <button key={option.id} type="button" aria-pressed={selected} aria-disabled={blocked}
          className={classes('ask-interview-answer', classNames?.answer?.(option, { selected, disabled: blocked }))}
          onClick={event => { void submit(option.id, event.detail === 0 ? 'keyboard' : 'tap'); }}>
          {option.label}
        </button>;
      })}
    </div>
  </section>;
}
