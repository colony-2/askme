# Interview card

Install the authorized `@askme/interview-card` tarball in a host with React and React DOM `18.3.1`. Both are `^18.3.1` peers; the package contains neither runtime.

```tsx
import { InterviewCard, interviewNavigation, startInterview } from '@askme/interview-card';
import '@askme/interview-card/style.css';

// Initialize the host's state once per packet, optionally with restored answers.
const initial = startInterview(packet, savedAnswers);
const nav = interviewNavigation(packet, state);

<InterviewCard
  question={nav.question}
  selectedOptionId={nav.currentAnswer?.option_id}
  disabled={saving}
  questionRef={headingRef}
  onAnswer={saveAndCommitIfCurrent}
  classNames={{
    question: 'product-question',
    answer: (option, { selected }) => `product-answer-${option.id}${selected ? ' is-selected' : ''}`,
  }}
/>;
```

The default view is the question and the supplied answer buttons, in a row on wide containers and a stack on narrow ones. Click, tap, Enter, and Space work with native buttons; the card renders no navigation, error, progress, or rejection controls. `question: null` renders nothing. `disabled` prevents activation, and a pending `onAnswer` suppresses duplicate activations. A failed save leaves selection and focus where they were; the host supplies any feedback. `questionRef` lets the host focus the heading after an intentional navigation. The optional `classNames` slots (`root`, `question`, `answers`, `answer`) add classes to stable semantic hooks. `style.css` supplies low-specificity defaults; override them or omit the CSS import and supply layout and visible focus styles yourself.

The host owns navigation and storage. Use `canBack`, `canForward`, `back()`, and `forward()` to wire host controls. Back preserves committed answers and can reopen the final question from completion. Forward does not skip an unanswered question. `record(answer)` validates the current question and returns a replacement state without advancing; invalid answers return the same state. Changing a choice prunes answers no longer reachable but preserves independent answers. `none_fit` with `not_sure` or `dont_care` matches that reserved prerequisite; other rejections match `none_fit`. The host may supply such controls and send the unchanged `AnswerV1` format, including reason and optional trimmed text. The helpers never fetch or save.

Save the replacement answers with the packet ID and commit the new state only after a successful save. Check a host revision inside the state update, incrementing it on navigation, packet replacement, and accepted saves; comparing only the current question will miss a user leaving and returning during a save. Reset with `startInterview` on packet replacement; `interviewNavigation` rejects state from a different packet. See the [clean host example](../../tests/integration/react-host/app.tsx), which auto-advances by default and demonstrates explicit host Back/Forward controls on `?controls`. A finished route is not proposal approval.

Build with `npm ci --ignore-scripts && npm run build`, then use `npm pack --ignore-scripts`. The output is ESM, declarations, and scoped CSS; there is no bundling step or Ask application dependency.
