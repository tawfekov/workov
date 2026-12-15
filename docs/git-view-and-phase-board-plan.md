# Plan: four-phase board and the per-project Git view

**Status (2026-11-30): built in the running hub dashboard, not committed.** Done: four-phase board with stacked, collapsible stages;
board filters popup and Board/List tabs; Git read API (`scripts/wv_git_view.py` plus `/api/git/...` and `/vendor/...` routes in
`dashboard-server.py`); Git page (Projects link, Files and Worktrees tabs); a Git tab in the ticket drawer. The hub copy is
`~/Workov/hub/.claude/` and is git-excluded; the `vendor/worker-fleet` copy in this repo is far older and was not touched.
Open: sync to the vendor copy, tests for the server module, and the three questions at the end.

Mockup (three views: board, Projects page with a Git link, Git view): https://claude.ai/artifact/BaJ5nsJaCH8c9tjbjNF6AJ

The dashboard source is `vendor/worker-fleet/.claude/` (`dashboard/index.html`, `scripts/dashboard-server.py`). The running hub copy is `~/Workov/hub/.claude/`. These four tickets edit the vendor copy and are then synced to the hub the way earlier dashboard patches were.

## Goals

1. The board groups its eight stages into four phases.
2. Each project has a Git page, linked from the Projects tab, with two views: the files of the default branch, and every ticket worktree with its changes and commits.

## Decisions (from the owner)

- Four phases: **Prepare**, **Build**, **Check**, **Done**.
- Use packages for the display; do not hand-build a diff or code viewer.
- The Git view is a Projects-page link to its own page, with tabs **Files** and **Worktrees**.
- Read-only. No staging, committing or discarding from the dashboard.

## Phase mapping (ticket 1)

| Phase | Stages (unchanged) |
| --- | --- |
| Prepare | Draft, Plan, Design, Todo |
| Build | Building |
| Check | Review, Deliver |
| Done | Done |

`STAGES` and `STAGE_OF_STATUS` in `index.html` stay as they are. A new `PHASES` list says which stages sit in which phase. A ticket keeps its real status and its column; only the grouping and the headings change. A needs-you flag keeps the card in its column.

## Packages

| Package | Used for | Notes |
| --- | --- | --- |
| diff2html | unified and side-by-side diff of a worktree change | ship the JS and CSS inside the dashboard assets; do not load from a CDN |
| highlight.js | syntax colouring in the file viewer | load only the languages the repos use (ts, html, css, json, md, py, sh, yaml) |

No server-side package. The server calls plain `git`. A new runtime dependency needs the owner's approval; both packages are browser-side and vendored.

## Server contract (ticket 2)

All endpoints are GET, read-only, scoped to one project (the existing `ctx`/project prefix) and rate-limited like the rest of the API.

| Endpoint | Returns |
| --- | --- |
| `/api/git/<project>/summary` | default branch, its head sha and subject, ahead/behind of origin, worktree count, how many have uncommitted changes |
| `/api/git/<project>/tree?ref=<default>&path=` | one directory level: name, type, size |
| `/api/git/<project>/file?ref=<default>&path=` | file text, size, language hint; refuses binary and files over 1 MB |
| `/api/git/<project>/worktrees` | per worktree: path, branch, ticket id and title (matched from the branch name `NNN-slug` and the board), status, uncommitted count, commits ahead of the default branch |
| `/api/git/<project>/worktree/<id>/changes` | changed files with status (A/M/D/R), plus the unified diff of one file on request |
| `/api/git/<project>/worktree/<id>/commits` | commits ahead of the default branch: sha, subject, author, age |
| `/api/git/<project>/worktree/<id>/tree` and `/file` | the working copy of that worktree, including uncommitted edits |

Rules:

- Paths are resolved against the repository or worktree root and must stay inside it; `..`, absolute paths and symlinks that leave the root are refused.
- Ignored files are never served (`git check-ignore`), so `.env` and `environment.prod.ts` cannot leak.
- Text served from files goes through the existing secret scrubber (`scrub_secret_bytes`), as evidence files do today.
- Output is capped: 1 MB per file, 2 MB per diff, 500 commits, 5000 tree entries; the response says when it was truncated.
- `git` runs with a timeout and without a console window, like the other calls in the server.

## Tickets

### 1. Group the board stages into four phases

- **Mode:** solo. **Runs:** alongside. **Files:** `dashboard/index.html` only.
- Add `PHASES = [{id:'prepare',…},{id:'build',…},{id:'check',…},{id:'done',…}]`. Render each phase as a group holding its stage columns.
- Phase heading shows the name and the ticket count; clicking it collapses the group to its count. The collapsed state is kept in `localStorage` per project, with a `try/catch` so it renders without storage.
- The comment that describes a four-column board (ticket 092) is corrected to match.
- Works at desktop and phone width: on a phone the phases stack and the stage columns inside one phase scroll sideways.
- **Checks:** every status lands in the phase of its stage; a blocked ticket stays in Building; collapsing keeps the count; 1280 px and 390 px, light and dark.

### 2. Git read API on the dashboard server

- **Mode:** solo. **Runs:** alongside. **Files:** `scripts/dashboard-server.py` and a new `scripts/wv_git_view.py` for the git calls (the server file is already near 7000 lines).
- Implements the endpoints and rules above. Reuses `wv_worktree_of` for branch to worktree and the board for ticket titles.
- **Checks (unit, no browser):** a path with `..` or an absolute path is refused; a symlink out of the root is refused; an ignored file is refused; a binary file and a file over the cap are refused with a clear message; output truncation is reported; worktree to ticket matching for `feat/003-organization-details-page` and for a worktree with no ticket; a detached HEAD worktree is listed without crashing; a project with no git repository answers a clear error, not a 500.

### 3. Git page: Projects link and the Files tab

- **Mode:** solo. **Runs:** waits for 2. **Files:** `dashboard/index.html` (and the vendored `highlight.js` asset).
- Projects tab: a **Git** link on each project row opens `#git/<project>`.
- Git page header: project, default branch and head sha, worktree count, how many have changes.
- **Files** tab: a lazy-loading file tree on the left (one level per request), the file on the right with line numbers and highlight.js colouring, a path breadcrumb, and a note when the file is truncated or binary.
- Loading, empty (no repository) and error states with Retry.
- **Checks:** open a text file, a large file, a binary file and a missing path; keyboard operation of the tree (arrows, Enter); light and dark; 390 px stacks the tree above the file.

### 4. Git page: Worktrees tab

- **Mode:** solo. **Runs:** waits for 3. **Files:** `dashboard/index.html` (and the vendored `diff2html` assets).
- A list of every ticket worktree: ticket id and title, branch, ticket stage chip, clean or "N uncommitted", commits ahead of the default branch. The current ticket's worktree is pre-selected when the page is opened from a ticket.
- Detail pane with three tabs: **Changes** (file list with A/M/D/R and the selected file's diff in diff2html, unified or side by side), **Commits** (sha, subject, age), **Files** (the same tree and viewer, rooted at that worktree).
- A worktree that was removed after delivery disappears from the list; a branch with no worktree shows its commits from the remote branch, with Changes read-only.
- **Checks:** a worktree with uncommitted edits, one that is clean, one with 300+ changed files (list is paged, the diff of one file loads on demand), a renamed file, a deleted file, a CRLF-only file shows no diff noise; 390 px; light and dark.

## Order and risk

1 and 2 can run together. 3 needs 2. 4 needs 3. If only one is built first, build 1: it is visual-only and needs no server change.

- **Path and secret exposure** is the main risk (ticket 2); the checks above are the acceptance test for it, and the review must read the path-resolution function line by line.
- **A very large repository** can make `git status` slow; the server must time out and say so rather than hang the dashboard.
- **The dashboard runs in several copies** (vendor, hub, per-fleet `.claude`). After each ticket the change must be synced to the hub copy and the server restarted; this is a known step from earlier dashboard patches.
- **CSP:** the dashboard is not under the artifact CDN rules, but the vendored CSS and JS must be served from the dashboard itself so nothing loads from outside.

## Open questions

1. Should the Files view also offer the default branch's history (a commit list for a path), or is the worktree Commits tab enough?
2. Should the Git link also appear on each ticket's drawer, opening the Worktrees tab with that ticket selected?
3. Is a Git view needed for the other projects in `fleets.json` from day one, or only the project open in the dashboard?
