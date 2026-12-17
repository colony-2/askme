import assert from 'node:assert/strict';
import {test} from 'node:test';
import {resolveSwipe} from '../../app/static/practice-board.mjs';

test('swipes require 55 CSS px on the dominant axis and less than 55% cross-axis travel', () => {
  for (const [dx, dy, expected] of [
    [54, 0, null], [0, -54, null], [55, 0, 'right'], [-55, 0, 'left'],
    [0, 55, 'down'], [0, -55, 'up'], [70, 70, null], [100, 55, null],
    [54, -100, 'up'], [-100, 54, 'left'],
  ]) assert.equal(resolveSwipe(dx, dy), expected, `${dx}, ${dy}`);
});
