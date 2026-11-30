import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { interviewNavigation, startInterview } from '@askme/interview-card';

const audited = JSON.parse(readFileSync(new URL('./public/audited.json', import.meta.url), 'utf8'));
const budget = JSON.parse(readFileSync(new URL('./public/budget.json', import.meta.url), 'utf8'));

function answer(questionId, optionId) {
  return { schema_version: 1, question_id: questionId, question_version: audited.questions.find(
    question => question.id === questionId).version, method: 'tap', option_id: optionId };
}

test('restore saved answers, dropping stale, invalid, retired and unreachable records', () => {
  const history = answer('history', 'month');
  const immediate = answer('frequency', 'immediate');
  const saved = startInterview(audited, [history, immediate, { ...answer('channel', 'push'), question_version: 'stale' },
    answer('quiet', 'pause'), answer('digest', 'morning'), { ...history, question_id: 'redundant' }]);
  assert.deepEqual(saved.answers, [immediate, history]);
  const nav = interviewNavigation(audited, saved);
  assert.equal(nav.question.id, 'channel');
  assert.equal(nav.currentAnswer, null);
  assert.equal(nav.canForward, false);
  assert.equal(nav.forward(), saved);
  assert.deepEqual(interviewNavigation(audited, nav.back()).currentAnswer, immediate);
});

test('invalid or stale submissions cannot change state', () => {
  const state = startInterview(audited);
  const nav = interviewNavigation(audited, state);
  const immediate = answer('frequency', 'immediate');
  for (const invalid of [answer('history', 'year'), { ...immediate, schema_version: 2 },
    { ...immediate, question_version: 'stale' }, { ...immediate, option_id: 'missing' },
    { ...immediate, rejection_reason: 'other', response_text: 'some text' },
    { ...immediate, option_id: 'none_fit', rejection_reason: 'unknown' },
    { ...immediate, option_id: 'none_fit', rejection_reason: 'other', response_text: '   ' },
    { ...immediate, option_id: 'none_fit', rejection_reason: 'not_sure', response_text: 'a'.repeat(2001) }]) {
    assert.equal(nav.record(invalid), state);
  }
  assert.throws(() => interviewNavigation(budget, state), /different packet/);
});

test('start, completed, and empty boundaries are stable', () => {
  const initial = startInterview(audited);
  const start = interviewNavigation(audited, initial);
  assert.equal(start.back(), initial);
  const answered = [answer('frequency', 'weekly'), answer('history', 'year')];
  const done = startInterview(audited, answered);
  const complete = interviewNavigation(audited, done);
  assert.equal(complete.question, null);
  assert.equal(complete.forward(), done);
  assert.equal(complete.record(answered[0]), done);
  const last = complete.back();
  assert.equal(last.currentQuestionId, 'history');
  assert.equal(last.answers, done.answers);
  const empty = { ...audited, questions: [] };
  const emptyState = startInterview(empty, answered);
  const emptyNav = interviewNavigation(empty, emptyState);
  assert.equal(emptyNav.question, null);
  assert.deepEqual(emptyState.answers, []);
  assert.equal(emptyNav.back(), emptyState);
  assert.equal(emptyNav.forward(), emptyState);
});
