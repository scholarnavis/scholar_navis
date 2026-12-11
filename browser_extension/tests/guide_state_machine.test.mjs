import test from 'node:test';
import assert from 'node:assert/strict';

import {
  advanceStep,
  prevStep,
  reconcileNavigation,
  startGuide,
  stopGuide,
} from '../shared/guide_state_machine.js';

test('guide_state_machine tracks cross-page navigation, new tabs via openerTabId, and iframe remapping', () => {
  const plan = {
    summary: '进入 BLAST 并填写参数',
    guide_steps: [
      {
        step_number: 1,
        title: '打开 BLAST 工具',
        action_type: 'click',
        selector: '#nav-blast',
        target_url: 'https://db.org/tools/blast',
        opens_new_tab: true,
      },
      {
        step_number: 2,
        title: '选择数据库',
        action_type: 'select',
        selector: '#db-select',
        url_pattern: '/tools/blast',
        frame_id: 99,
        frame_url_hint: '/embed/blast_frame',
      },
    ],
  };

  let state = startGuide(plan, 10, 'https://db.org/');
  assert.equal(state.active, true);
  assert.equal(state.currentIndex, 0);

  // User clicks link opening new tab 11 (openerTabId = 10)
  const navRes = reconcileNavigation(state, {
    tabId: 11,
    openerTabId: 10,
    url: 'https://db.org/tools/blast',
    availableFrames: [
      { frameId: 0, url: 'https://db.org/tools/blast' },
      { frameId: 42, url: 'https://db.org/embed/blast_frame?v=2' },
    ],
  });

  assert.equal(navRes.tracked, true);
  assert.equal(navRes.advanced, true);
  assert.equal(navRes.state.currentIndex, 1);
  assert.deepEqual(navRes.state.tabIds, [10, 11]);
  assert.equal(navRes.matchedStep.frame_id, 42);

  state = prevStep(navRes.state);
  assert.equal(state.currentIndex, 0);
  state = advanceStep(state);
  assert.equal(state.currentIndex, 1);
  state = advanceStep(state);
  assert.equal(state.active, false);

  const stopped = stopGuide(startGuide(plan, 10, 'https://db.org/'));
  assert.equal(stopped.active, false);
});
