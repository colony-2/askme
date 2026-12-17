import assert from 'node:assert/strict';
import {test} from 'node:test';
import {resolveSwipe} from '../../app/static/practice-board.mjs';

test('swipe previews begin at 10 CSS px and allow up to 60% cross-axis travel', () => {
  for (const [dx, dy, expected] of [
    [9, 0, null], [0, -9, null], [10, 0, 'right'], [-10, 0, 'left'],
    [0, 10, 'down'], [0, -10, 'up'], [70, 70, null], [100, 61, null],
    [60, -100, 'up'], [-100, 60, 'left'],
  ]) assert.equal(resolveSwipe(dx, dy), expected, `${dx}, ${dy}`);
});
