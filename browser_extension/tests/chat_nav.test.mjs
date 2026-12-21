import test from 'node:test';
import assert from 'node:assert/strict';

import {
  computeTurnTopScrollY,
  findCurrentTurnJumpTarget,
  shouldShowScrollBottom,
} from '../shared/chat_nav.js';

test('findCurrentTurnJumpTarget targets the user question of the current Q&A turn, not conversation top', () => {
  const messages = [
    { top: 12, height: 60, isUser: true }, // Turn 1 Q
    { top: 82, height: 900, isUser: false }, // Turn 1 A
    { top: 992, height: 70, isUser: true }, // Turn 2 Q
    { top: 1072, height: 1400, isUser: false }, // Turn 2 A
    { top: 2482, height: 60, isUser: true }, // Turn 3 Q
    { top: 2552, height: 300, isUser: false }, // Turn 3 A
  ];
  const vh = 600;

  // Reading deep inside Turn 2's long answer (scrollTop=1600, centerY=1900)
  const inTurn2 = findCurrentTurnJumpTarget(messages, 1600, vh);
  assert.equal(inTurn2.targetIndex, 2); // Turn 2 Q, NOT Turn 1 Q (index 0)
  assert.equal(inTurn2.targetTop, 992);
  assert.equal(inTurn2.shouldShow, true);
  assert.equal(computeTurnTopScrollY(inTurn2.targetTop), 982);

  // Already scrolled to Turn 2's user question (scrollTop=982) -> button hides
  const atTurn2Top = findCurrentTurnJumpTarget(messages, 982, vh);
  assert.equal(atTurn2Top.targetIndex, 2);
  assert.equal(atTurn2Top.shouldShow, false);

  // Reading Turn 1's answer after Turn 1 Q scrolled off-screen
  const inTurn1 = findCurrentTurnJumpTarget(messages, 300, vh);
  assert.equal(inTurn1.targetIndex, 0);
  assert.equal(inTurn1.shouldShow, true);

  // Reading Turn 3 after Turn 3 Q scrolled off the top
  const inTurn3 = findCurrentTurnJumpTarget(messages, 2520, vh);
  assert.equal(inTurn3.targetIndex, 4); // Turn 3 Q
  assert.equal(inTurn3.shouldShow, true);
});

test('findCurrentTurnJumpTarget handles long user prompt and standalone assistant fallback', () => {
  // Very long user message whose top scrolled out of view
  const longUser = [{ top: 20, height: 1000, isUser: true }];
  const resUser = findCurrentTurnJumpTarget(longUser, 400, 500);
  assert.equal(resUser.targetIndex, 0);
  assert.equal(resUser.shouldShow, true);

  // Standalone assistant message with no preceding user question
  const soloAssistant = [{ top: 10, height: 1200, isUser: false }];
  const resSolo = findCurrentTurnJumpTarget(soloAssistant, 500, 500);
  assert.equal(resSolo.targetIndex, 0);
  assert.equal(resSolo.shouldShow, true);

  // Empty chat
  const resEmpty = findCurrentTurnJumpTarget([], 0, 500);
  assert.equal(resEmpty.targetIndex, -1);
  assert.equal(resEmpty.shouldShow, false);
});

test('shouldShowScrollBottom reflects distance from bottom accurately', () => {
  assert.equal(shouldShowScrollBottom(0, 600, 500), false);
  assert.equal(shouldShowScrollBottom(850, 600, 1600), false); // dist = 150 <= 160
  assert.equal(shouldShowScrollBottom(800, 600, 1600), true); // dist = 200 > 160
});
