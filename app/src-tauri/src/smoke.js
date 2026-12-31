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
    document.title = 'WORKOV_SMOKE_OK';
  } catch {
    document.title = 'WORKOV_SMOKE_FAILED';
  }
})();
