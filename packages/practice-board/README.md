# @askme/practice-board

A controlled React 18 practice board. Import the component and its scoped CSS separately:

```tsx
import { PracticeBoard, type PracticeBoardProps } from '@askme/practice-board';
import '@askme/practice-board/style.css';
```

The `choices` tuple is left, right, then optional up. Each choice has a stable, unique `id` within the question and a `label`. The optional `lowerAction` has its own `id`, `label`, and `onActivate`; it never calls `onSelect`.

Set `questionId` to the logical question and change `presentationKey` whenever you replace or revisit a showing. Keep the key stable when echoing or clearing a draft via `selectedOptionId`. The board reports the current question ID, presentation key, clicked option or action ID, and input method (`tap`, `swipe`, or `keyboard`). Treat these as intents and check they match the current showing. The host owns draft state, navigation, any lower-action workflow, and submission.

The board responds to the width of its container. It only handles unmodified directional arrows from its focused handle and buttons for directions that are available. `disabled` prevents interaction, including a pending drag.

To build from the Ask source checkout, run `npm ci --ignore-scripts` and `npm run build` in this directory. The build copies the exact DOM controller and stylesheet served by the standalone demo. The packed export needs neither the checkout nor a session server at runtime.
