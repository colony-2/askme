import type {PracticeBoardProps} from './index.js';

export function mountPracticeBoard(root: HTMLElement): {
  update(props: PracticeBoardProps): void;
  destroy(): void;
};
