// Pure helpers for chat turn-top and bottom floating navigation buttons.

export const JUMP_TOP_HIDE_TOLERANCE_PX = 8;
export const JUMP_TOP_SCROLL_PADDING_PX = 10;
export const SCROLL_BOTTOM_THRESHOLD_PX = 160;

/**
 * Locate the user prompt (or fallback assistant card) that opens the Q&A turn
 * currently being read around the viewport vertical midline.
 *
 * @param {Array<{ top: number, height: number, isUser: boolean }>} messages
 *   Visible message cards sorted top-to-bottom in scroll-content coordinates.
 * @param {number} scrollTop Current scroll offset of the chat container.
 * @param {number} viewportHeight Visible height of the chat container.
 * @returns {{ targetIndex: number, targetTop: number, shouldShow: boolean }}
 */
export function findCurrentTurnJumpTarget(messages, scrollTop, viewportHeight) {
  if (!Array.isArray(messages) || messages.length === 0 || !(viewportHeight > 0)) {
    return { targetIndex: -1, targetTop: 0, shouldShow: false };
  }

  const centerY = scrollTop + viewportHeight / 2;
  let activeIdx = -1;
  for (let i = 0; i < messages.length; i++) {
    if (messages[i].top <= centerY) {
      activeIdx = i;
    } else {
      break;
    }
  }
  if (activeIdx < 0) {
    return { targetIndex: -1, targetTop: 0, shouldShow: false };
  }

  // Walk back to the user prompt that started this Q&A turn (one-question / one-answer pair).
  let targetIdx = activeIdx;
  for (let j = activeIdx; j >= 0; j--) {
    if (messages[j].isUser) {
      targetIdx = j;
      break;
    }
  }

  const target = messages[targetIdx];
  const shouldShow = target.top < scrollTop - JUMP_TOP_HIDE_TOLERANCE_PX;
  return {
    targetIndex: targetIdx,
    targetTop: target.top,
    shouldShow,
  };
}

export function computeTurnTopScrollY(targetTop) {
  return Math.max(0, Math.round((Number(targetTop) || 0) - JUMP_TOP_SCROLL_PADDING_PX));
}

export function shouldShowScrollBottom(scrollTop, viewportHeight, scrollHeight) {
  if (!(viewportHeight > 0) || !(scrollHeight > viewportHeight)) return false;
  return scrollHeight - scrollTop - viewportHeight > SCROLL_BOTTOM_THRESHOLD_PX;
}
