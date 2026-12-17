import {useEffect, useLayoutEffect, useRef} from 'react';
import {mountPracticeBoard} from './practice-board.mjs';

type Choice = {id: string; label: string};
type Intent = {
  questionId: string;
  presentationKey: string;
  method: 'tap' | 'swipe' | 'keyboard';
};
type Selection = Intent & {optionId: string; rejectionReason?: string; responseText?: string};

export interface PracticeNavigation {
  title?: string;
  canBack: boolean;
  canForward: boolean;
  onBack: () => void;
  onForward: () => void;
  onFinish?: () => void;
  onMenu?: () => void;
}

export interface PracticeBoardProps {
  questionId: string;
  presentationKey: string;
  prompt: string;
  topic?: string;
  changeReason?: string;
  choices: readonly [Choice, Choice, Choice?];
  selectedOptionId: string | null;
  previousResponse?: string;
  previousRejectionReason?: string;
  stage?: '' | 'reason' | 'text';
  onStageChange?: (stage: '' | 'reason' | 'text') => void;
  disabled: boolean;
  navigation?: PracticeNavigation;
  onSelect: (intent: Selection) => void | boolean | Promise<void | boolean>;
  lowerAction?: (Choice & {onActivate: (intent: Intent & {actionId: string}) => void}) | null;
}

const useBoardEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;

export function PracticeBoard(props: PracticeBoardProps) {
  const root = useRef<HTMLDivElement>(null);
  const board = useRef<ReturnType<typeof mountPracticeBoard> | null>(null);

  useBoardEffect(() => {
    if (!root.current) return;
    const mounted = mountPracticeBoard(root.current);
    board.current = mounted;
    return () => { mounted.destroy(); board.current = null; };
  }, []);

  useBoardEffect(() => { board.current?.update(props); });

  return <div ref={root} />;
}
