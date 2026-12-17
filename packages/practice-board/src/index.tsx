import {useEffect, useLayoutEffect, useRef} from 'react';
import {mountPracticeBoard} from './practice-board.mjs';

type Choice = {id: string; label: string};
type Intent = {
  questionId: string;
  presentationKey: string;
  method: 'tap' | 'swipe' | 'keyboard';
};

export interface PracticeBoardProps {
  questionId: string;
  presentationKey: string;
  prompt: string;
  choices: readonly [Choice, Choice, Choice?];
  selectedOptionId: string | null;
  disabled: boolean;
  onSelect: (intent: Intent & {optionId: string}) => void;
  lowerAction?: Choice & {onActivate: (intent: Intent & {actionId: string}) => void};
}

const useBoardEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;

export function PracticeBoard(props: PracticeBoardProps) {
  const root = useRef<HTMLElement>(null);
  const board = useRef<ReturnType<typeof mountPracticeBoard> | null>(null);

  useBoardEffect(() => {
    if (!root.current) return;
    const mounted = mountPracticeBoard(root.current);
    board.current = mounted;
    return () => { mounted.destroy(); board.current = null; };
  }, []);

  useBoardEffect(() => { board.current?.update(props); });

  return <div className="ask-practice-shell">
    <article className="ask-practice-board" aria-label={props.prompt} ref={root} />
  </div>;
}
