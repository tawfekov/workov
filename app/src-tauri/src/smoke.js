// Only evaluated with --smoke-test. All actions run on the tour's sample ticket.
(() => {
  try {
    const guide = document.querySelector('#wv-guide');
    const find = selector => guide.querySelector(selector);
    const step = () => find('[aria-current="step"] .wg-label').textContent;
    const practice = expected => {
      find('.wg-action').click();
      if (find('.wg-status').textContent !== expected) throw Error();
    };
    if (!document.querySelector('#tab-kanban')) throw Error();
    document.querySelector('#wv-guide-open').click();
    for (const [label, status] of [
      ['Projects', 'Connected'], ['Settings', 'Saved'], ['Dispatch', 'Specifying'],
      ['Pause & resume', 'Paused'], ['Review', 'Approved'], ['Save & return', 'Saved']
    ]) {
      if (!guide.open || step() !== label) throw Error();
      practice(status);
      if (status === 'Paused') {
        find('.wg-exit').click();
        const resume = document.querySelector('#wv-guide-start');
        if (guide.open || resume.textContent !== 'Resume tour') throw Error();
        resume.click();
        if (!guide.open || step() !== label || find('.wg-status').textContent !== 'Paused') throw Error();
        practice('Running');
      }
      find('.wg-next').click();
    }
    if (guide.open) throw Error();

    // The closed panel has no transitions. Compare the live desktop buttons to
    // an existing System button without persisting any theme preferences.
    const root = document.documentElement;
    const original = ['data-theme', 'data-mode'].map(key => [key, root.getAttribute(key)]);
    const buttons = document.querySelectorAll('#system-panel [data-desktop-action]');
    const reference = document.querySelector('#sys-processes-btn');
    if (buttons.length !== 3 || !reference) throw Error();
    try {
      for (const style of ['andon', 'workov', 'cyberpunk']) {
        for (const mode of ['light', 'dark']) {
          root.dataset.theme = style === 'andon' ? mode : style;
          root.dataset.mode = mode;
          const expected = getComputedStyle(reference);
          for (const button of buttons) {
            const actual = getComputedStyle(button);
            for (const key of ['backgroundColor', 'color', 'borderTopColor', 'borderRadius', 'fontFamily', 'fontWeight', 'minHeight']) {
              if (actual[key] !== expected[key]) throw Error();
            }
          }
        }
      }
    } finally {
      for (const [key, value] of original) {
        if (value === null) root.removeAttribute(key);
        else root.setAttribute(key, value);
      }
    }
    document.title = 'WORKOV_SMOKE_OK';
  } catch {
    document.title = 'WORKOV_SMOKE_FAILED';
  }
})();
