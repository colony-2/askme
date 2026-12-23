# @askme/practice-board

A controlled React 18 interview board with the same layout and controls as the standalone interview. Import the component and its scoped CSS separately.

```tsx
import { PracticeBoard, type PracticeBoardProps } from '@askme/practice-board';
import '@askme/practice-board/style.css';
```

The `choices` tuple is left, right, then optional up. Each choice has a stable `id` and a `label`. By default, Down opens the board's built-in Other and keeps the question in view. Choosing a reason or confirming text emits one `onSelect` call for the original question, with `optionId: 'none_fit'`, its `rejectionReason`, and any `responseText`. Opening Other or opening the text editor emits no selection. Supply a custom `lowerAction` to handle Down yourself, or pass `null` to omit it.

Set `questionId` to the logical question and change `presentationKey` whenever you replace or revisit a showing. Pass the saved `selectedOptionId`, `previousRejectionReason`, and `previousResponse` when reviewing an answer. The board reports the question ID, presentation key, selected option or action, and input method (`tap`, `swipe`, or `keyboard`). Check those identifiers before accepting a save. Set `disabled` while saving or navigating.

Provide `navigation` with `canBack`, `canForward`, `onBack`, and `onForward` to display the shared history controls. Supply `onFinish` for Finish, and `title` and `onMenu` for the mobile status and menu. The host stores answers and connects browser history to its current question. To put Other in browser history, supply `stage` and `onStageChange`. The [integration host](../../tests/integration/practice-board-host/app.tsx) shows how to wire these controls.

In Cortex, the board emits choice and lower-action intents. Cortex supplies its own Other through `lowerAction`, owns draft saves and navigation, and implements final Send outside the board.

Desktop uses a center drag handle, directional buttons and arrow keys, a Back and Forward control above the card, and Finish below it. On screens up to 800 px, use inward edge pulls or taps, with Back, Forward, and the Finish checkmark above the question. **OK** saves typed text on both layouts. Enter also saves on desktop and inserts a newline on mobile.

In the embed, Tab to an answer button or the visible drag handle to use the arrow shortcuts. An unmodified arrow activates the available answer or lower action in that direction on the focused, enabled board only, and only then does the board prevent the key's default action. Modified arrows, arrows on the page body, in text fields, or on other controls (including Back, Forward, and Finish), and arrows for unavailable directions are left alone. Use Enter or Space to activate a focused answer button. These focus rules do not change the standalone interview's shortcuts.

To build from the Ask source checkout, run `npm ci --ignore-scripts` and `npm run build` in this directory. The build packages the same renderer, gesture handling, and scoped stylesheet served by the standalone interview.

For a pinned Git install, use pnpm `10.0.0` and pin the full Ask commit and `/packages/practice-board` subdirectory. Leave scripts enabled: pnpm installs the board's build dependencies from this directory's frozen pnpm lock and runs `prepack`. The root pnpm lock selects the package manager for Git preparation; it does not hold the board's build dependencies. No generated files are tracked. An install with scripts disabled may exit successfully without providing either export.

For npm tarball testing, run the explicit npm build above before `npm pack --ignore-scripts`. Plain `npm pack` runs `prepack`, which requires pnpm.
