// The guide never calls the dashboard API. All example buttons operate on this local exercise.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const launcher = byId('wv-guide-open');
  const invite = byId('wv-guide-invite');
  const system = byId('wv-guide-system');
  const start = byId('wv-guide-start');
  if (!launcher || !system || !invite || !window.HTMLDialogElement) return;

  const key = 'workov.quick-tour.v1';
  const choices = ['Claude · Sonnet', 'Codex · Default', 'OpenCode · demo/coder'];
  const steps = [
    {
      label: 'Projects', title: 'Connect a project', anchor: '[data-tab="projects"]',
      path: 'Projects → Add project',
      copy: 'In the desktop app, choose Add project and pick a local Git repository. Workov creates a managed copy for its agents. Your original checkout stays separate.',
      tip: 'Turn a project off to prevent new starts. Use Pause to stop work that’s already running.',
      sample: 'Shop', idle: 'Local Git repository', action: 'Add project', done: 'Connected', result: 'Shop is ready. Its tickets will appear on the Board.',
    },
    {
      kind: 'model', label: 'Settings', title: 'Choose who does the work', anchor: '[data-tab="providers"]',
      path: 'Providers → Agents & planner',
      copy: 'In Providers, sign in or connect a provider with its API key. Under Agents & planner, choose a runtime and model for each role. Try saving a worker model below.',
      tip: 'For a project, use the gear on its card. For one ticket, open Models. Enable the override and save. Changes apply at the next agent start.',
      sample: 'Worker model', idle: 'Choose a model', action: 'Save changes', done: 'Saved', result: 'The sample worker will use this model on its next start.',
    },
    {
      label: 'Dispatch', title: 'Start with a draft', anchor: '[data-tab="kanban"]',
      path: 'Board → Open a draft → Dispatch',
      copy: 'Ask Pico, the desktop assistant, to draft a ticket for your project. Include the goal and how to check it. Read the brief on the Board before dispatching.',
      tip: 'A draft waits for you. Dispatch starts the workflow. Open a ticket to follow its stages, logs and questions.',
      sample: 'Add a retry button', idle: 'Draft', action: 'Dispatch', done: 'Specifying', result: 'The planner can now turn your brief into requirements.',
    },
    {
      kind: 'pause', label: 'Pause & resume', title: 'Take a break safely', anchor: '#wv-pause-btn',
      path: 'Top bar → Pause all',
      copy: 'Pause all stops workers across projects. Wait for Paused. Choose Resume all to continue, or close the message to stay paused. Use the same control to return.',
      tip: 'For just one ticket, open it and choose More → Pause or Resume. Pausing live updates only stops the dashboard from refreshing.',
      sample: 'Shop workers', idle: 'Running', action: 'Pause all', done: 'Paused', result: 'Branches and files stay on disk. Try Resume all.',
    },
    {
      kind: 'review', label: 'Review', title: 'Decide what ships', anchor: '[data-tab="kanban"]',
      path: 'Board → Filters → Attention → Needs you',
      copy: 'Answer questions and pick a review when the draft merge request is ready. Check the evidence and changes before approving delivery.',
      tip: 'Approval covers the reviewed commit. If the code changes, review the new revision. Finish without delivery leaves the draft in place.',
      sample: 'Add a retry button', idle: 'Review complete', action: 'Approve delivery', done: 'Approved', result: 'Only this sample revision has approval. Nothing was published.',
    },
    {
      kind: 'file', label: 'Save & return', title: 'Pick up where you left off', anchor: '[data-tab="workspace"]',
      path: 'Workspace → Open file → Ctrl+S or ⌘S',
      copy: 'Workov keeps ticket progress on disk. Save edits in Workspace and use Save in settings. To find paused tickets, go to Board → Filters → Attention → Paused.',
      tip: 'Closing the desktop window leaves work running in the tray. Pause first to stop workers. Reopen this tour with the question mark or System in the top bar.',
      sample: 'README.md', idle: 'Unsaved changes', action: 'Save file', done: 'Saved', result: 'Saving writes a file to disk. A Git commit is a separate step.',
    },
  ];

  // Only an index and fixed practice choices are stored. No live project or account data.
  const fresh = () => ({ step: 0, status: 'new', trials: steps.map(() => 0), model: 0, hidden: false });
  function read() {
    try {
      const data = JSON.parse(localStorage.getItem(key));
      const valid = (i, count) => Number.isInteger(i) && i >= 0 && i < count;
      if (data && ['new', 'active', 'finished'].includes(data.status) && valid(data.step, steps.length)
          && valid(data.model, choices.length) && Array.isArray(data.trials) && data.trials.length === steps.length
          && data.trials.every((v, i) => valid(v, ['pause', 'review'].includes(steps[i].kind) ? 3 : 2))) {
        return { step: data.step, status: data.status, trials: data.trials, model: data.model, hidden: data.hidden === true };
      }
    } catch { /* Corrupt or unavailable storage starts a new guide. */ }
    return fresh();
  }
  let state = read();
  let opener = launcher;
  let previousScroll = 0;
  let frame;
  const tabs = byId('views');
  const dialog = document.createElement('dialog');
  dialog.id = 'wv-guide';
  dialog.setAttribute('aria-labelledby', 'wg-title');
  dialog.setAttribute('aria-describedby', 'wg-copy');
  dialog.innerHTML = `
    <div class="wg-spot" hidden aria-hidden="true"></div>
    <div class="wg-panel">
      <header><span class="wg-brand" aria-hidden="true">{ }</span><strong>Workov quick tour</strong>
        <span class="wg-count"></span>
        <button type="button" class="wg-close" aria-label="Close tour" title="Close tour (Esc)">×</button>
      </header>
      <div class="wg-layout">
        <nav aria-label="Tour steps"></nav>
        <section>
          <div class="wg-path"></div>
          <h2 id="wg-title" tabindex="-1"></h2>
          <p id="wg-copy"></p>
          <div class="wg-try">
            <div class="wg-kicker">Practice only <span>·</span> No live changes</div>
            <div class="wg-row">
              <div><strong class="wg-item"></strong><span class="wg-status"></span></div>
              <select aria-label="Sample worker model"></select>
              <button type="button" class="wg-action"></button>
            </div>
            <div class="wg-feedback" role="status"></div>
          </div>
          <p class="wg-tip"></p>
        </section>
      </div>
      <footer>
        <button type="button" class="wg-exit" title="Save tour progress on this device and close the tour">Save tour & exit</button>
        <button type="button" class="wg-back">Back</button>
        <button type="button" class="wg-next"></button>
      </footer>
    </div>`;
  document.body.append(dialog);
  const find = selector => dialog.querySelector(selector);
  const model = find('select');
  const action = find('.wg-action');
  const title = find('#wg-title');
  const spot = find('.wg-spot');
  const exit = find('.wg-exit');
  const nav = steps.map((step, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.innerHTML = '<span class="wg-num"></span><span class="wg-label"></span>';
    button.lastChild.textContent = step.label;
    button.setAttribute('aria-label', 'Step ' + (index + 1) + ', ' + step.label);
    button.onclick = () => go(index);
    find('nav').append(button);
    return button;
  });
  choices.forEach((value, i) => model.add(new Option(value, String(i))));

  function inviteState() {
    invite.hidden = state.hidden || state.status === 'finished';
    if (state.status === 'active') {
      invite.querySelector('strong').textContent = 'Continue your Workov tour';
      invite.querySelector('span').textContent = 'Step ' + (state.step + 1) + ' of ' + steps.length + ' · ' + steps[state.step].label;
      start.textContent = 'Resume tour';
    }
    system.textContent = state.status === 'finished' ? 'Replay Workov tour' :
      state.status === 'active' ? 'Resume Workov tour' : 'Workov quick tour';
  }

  function save() {
    try {
      localStorage.setItem(key, JSON.stringify(state));
    } catch {
      exit.textContent = 'Close tour';
      exit.title = 'Storage unavailable. Progress lasts until you reload.';
    }
    inviteState();
  }

  // Show the real control through a cutout. The native modal keeps the dashboard inert.
  function point() {
    if (!dialog.open) return;
    const target = document.querySelector('#z-top ' + steps[state.step].anchor);
    spot.hidden = true;
    if (!target) return;
    if (tabs && tabs.contains(target) && tabs.scrollWidth > tabs.clientWidth) {
      const edge = tabs.getBoundingClientRect();
      const bounds = target.getBoundingClientRect();
      if (bounds.left < edge.left || bounds.right > edge.right) {
        tabs.scrollLeft += bounds.left - edge.left - (edge.width - bounds.width) / 2;
      }
    }
    const rect = target.getBoundingClientRect();
    if (!rect.width || rect.top < 0 || rect.bottom + 5 >= find('.wg-panel').getBoundingClientRect().top) return;
    Object.assign(spot.style, { left: rect.left - 2 + 'px', top: rect.top - 2 + 'px',
      width: rect.width + 4 + 'px', height: rect.height + 4 + 'px' });
    spot.hidden = false;
  }
  function position() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(point);
  }

  function practice() {
    const i = state.step, step = steps[i], trial = state.trials[i];
    const paused = step.kind === 'pause' && trial === 1;
    const resumed = step.kind === 'pause' && trial === 2;
    const declined = step.kind === 'review' && trial === 2;
    find('.wg-item').textContent = step.sample;
    find('.wg-status').textContent = declined ? 'Draft kept' : resumed ? 'Running' : trial ? step.done : step.idle;
    model.hidden = step.kind !== 'model';
    model.selectedIndex = state.model;
    action.textContent = paused ? 'Resume all' : trial && !resumed ? 'Try again' : step.action;
    find('.wg-try').dataset.tried = String(trial !== 0);
    find('.wg-feedback').textContent = declined ? 'The draft stays open and the trackers stay unchanged.' :
      resumed ? 'Workers can start again when work is ready.' : trial ? step.result : '';
    skip.hidden = step.kind !== 'review' || !!trial;
  }

  const skip = document.createElement('button');
  skip.type = 'button';
  skip.className = 'wg-skip';
  skip.textContent = 'Finish without delivery';
  find('.wg-feedback').before(skip);
  skip.onclick = () => { state.trials[state.step] = 2; practice(); save(); action.focus(); };
  model.onchange = () => { state.model = model.selectedIndex; state.trials[state.step] = 0; practice(); save(); };
  action.onclick = () => {
    const i = state.step;
    state.trials[i] = steps[i].kind === 'pause' ? (state.trials[i] === 1 ? 2 : 1) : Number(!state.trials[i]);
    practice();
    save();
  };

  function go(index) {
    state.step = index;
    state.status = 'active';
    const step = steps[index];
    find('.wg-count').textContent = 'Step ' + (index + 1) + ' of ' + steps.length;
    find('.wg-path').textContent = step.path;
    title.textContent = step.title;
    find('#wg-copy').textContent = step.copy;
    find('.wg-tip').textContent = step.tip;
    nav.forEach((button, i) => {
      const completed = state.trials[i] > 0 && i !== index;
      button.toggleAttribute('data-complete', completed);
      button.firstChild.textContent = completed ? '✓' : i + 1;
      if (i === index) button.setAttribute('aria-current', 'step');
      else button.removeAttribute('aria-current');
    });
    find('.wg-back').disabled = index === 0;
    find('.wg-next').textContent = index === steps.length - 1 ? 'Finish tour' : 'Next →';
    practice();
    save();
    if (!dialog.open) dialog.showModal();
    title.focus({ preventScroll: true });
    find('section').scrollTop = 0;
    position();
  }
  function open(source) {
    if (dialog.open) return;
    opener = source;
    previousScroll = tabs?.scrollLeft || 0;
    if (state.status === 'finished') state = { ...fresh(), hidden: state.hidden };
    go(state.step);
  }
  function close(finished = false) {
    if (finished) state.status = 'finished';
    save();
    dialog.close();
    if (tabs) tabs.scrollLeft = previousScroll;
    (opener.getClientRects().length ? opener : launcher).focus({ preventScroll: true });
  }
  dialog.oncancel = event => { event.preventDefault(); close(); };
  dialog.onkeydown = event => {
    event.stopPropagation();
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      if (steps[state.step].kind === 'file' && !state.trials[state.step]) action.click();
    }
  };
  dialog.onclick = event => event.stopPropagation();
  find('.wg-close').onclick = exit.onclick = () => close();
  find('.wg-back').onclick = () => go(state.step - 1);
  find('.wg-next').onclick = () => state.step === steps.length - 1 ? close(true) : go(state.step + 1);
  byId('wv-guide-hide').onclick = () => { state.hidden = true; save(); launcher.focus(); };
  system.onclick = () => { byId('system-close').click(); open(byId('system-btn')); };
  start.onclick = () => open(start);
  launcher.onclick = () => open(launcher);
  window.addEventListener('resize', () => { if (dialog.open) position(); });
  launcher.hidden = system.hidden = false;
  inviteState();
})();
