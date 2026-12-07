/* Returned action plan review: one explicit decision per classification row the server flags.
 *
 * The server's check response is the only source of rows, statuses and frozen amounts, and the
 * server re-validates every decision on accept. This module prevents knowingly incomplete or invalid
 * submissions, never chooses for the reviewer, and keeps decisions for one check token only.
 *
 * Decision contract (POST action-plan/accept body {token, decisions}):
 *   keep  keeps the accepted status (an unrecognised accepted status becomes Unclassified).
 *         Keeping an accepted Good stock conflict needs a reason and leaves settlement blocked.
 *   use   accepts the returned status. Unavailable for unrecognised statuses and for Good stock
 *         that the frozen facts contradict.
 *   set   sets a canonical status (or Unclassified) and always needs a reason.
 * Action plan remark edits are routine and are accepted with the revision whatever the choice. */
(function (root) {
'use strict';
const GOOD = 'RSL>10M_Good stock';
const STATUSES = Object.freeze(['Actionable', 'Not actionable', 'Incorrect Stock', GOOD]);
const CHOICES = Object.freeze(['keep', 'use', 'set']);
const PAGE_SIZE = 50;
const LIST_PREVIEW = 20;
const REASON_LIMIT = 500;
/** Select value for an explicit Unclassified (blank) status, distinct from "nothing chosen". */
const BLANK = '__unclassified';
const FILTERS = Object.freeze({
  pending: 'Needs a decision',
  required: 'All classification decisions',
  conflicts: 'Classification conflicts',
  plans: 'Plan remark changes',
  all: 'All reviewed rows',
});
const SOURCES = {
  returned: 'Returned workbook', accepted: 'Accepted plan', previous_exact: 'Carried from last month',
  previous_fallback: 'Carried from last month (matched batch)', blank: 'No earlier entry', notes: 'Draft note',
};
const KINDS = {classification: 'Status change', cleared: 'Status cleared', conflict: 'Classification conflict', plan: 'Plan remark change'};

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const count = n => Number(n || 0).toLocaleString('en-GB');
const plural = (n, one, many = one + 's') => count(n) + ' ' + (n === 1 ? one : many);
const isStatus = status => STATUSES.includes(status);
const text = value => value == null ? '' : String(value);

/** Display text for a source label such as "previous_exact+notes". */
function sourceText(source) {
  if (!source) return 'Accepted plan';
  return String(source).split('+').map(part => SOURCES[part] || part).join(' + ');
}

/** Frozen amount for display: null when unavailable. A nonzero amount never displays as zero. */
function amountText(value, unit) {
  if (value == null || value === '' || !Number.isFinite(Number(value))) return null;
  const amount = Number(value), digits = unit === 'KL' ? 3 : 0, smallest = 10 ** -digits;
  const format = n => n.toLocaleString('en-GB', {maximumFractionDigits: digits});
  if (amount > 0 && amount < smallest) return '< ' + format(smallest);
  if (amount < 0 && amount > -smallest) return '> −' + format(smallest);
  return (amount < 0 ? '−' : '') + format(Math.abs(amount));
}

/** True when a Good stock label would contradict these frozen exposure amounts (nonzero or unavailable). */
function exposureAtRisk(row) {
  return [row.exposure_bdt, row.exposure_kl].some(v => v == null || !Number.isFinite(Number(v)) || Number(v) !== 0);
}

/** What the reviewer may choose for one server review row. Derived only from the server's row. */
function rowFacts(row) {
  const before = row.before_status ?? null, proposed = row.proposed_status ?? null;
  const conflict = row.classification_conflict === true;
  const unknownBefore = before != null && !isStatus(before);
  const unknownProposal = proposed != null && !isStatus(proposed);
  // The server marks a row as a conflict when the accepted or proposed Good label contradicts the
  // frozen facts; for other rows, nonzero or unavailable exposure already rules Good out.
  const goodBlocked = (conflict && (before === GOOD || proposed === GOOD)) || exposureAtRisk(row);
  let useProblem = null;
  if (unknownProposal) useProblem = `“${proposed}” is not a recognised status. Keep the accepted status or set one.`;
  else if (proposed === GOOD && goodBlocked) useProblem = 'Good stock is not valid for this batch: ' + (row.issue || 'its exposure is positive or unavailable') + '.';
  const required = row.requires_resolution === true;
  return {
    required, conflict, unknownBefore, unknownProposal, goodBlocked, useProblem,
    keepNeedsReason: conflict && before === GOOD,
    keepLabel: unknownBefore ? 'Keep as Unclassified' : 'Keep accepted',
    planChanged: text(row.before_plan) !== text(row.proposed_plan),
    // Conflicts and unrecognised statuses always need an individual decision.
    groupEligible: required && !conflict && !useProblem,
  };
}

/** Why a decision cannot be submitted yet, or null when it is complete and valid. */
function decisionProblem(facts, decision) {
  if (!facts.required) return null;
  if (!decision || !decision.choice) return 'Choose what to accept for this batch.';
  const reason = text(decision.reason).trim();
  if (decision.choice === 'use') return facts.useProblem;
  if (decision.choice === 'keep') return facts.keepNeedsReason && !reason ? 'Give a reason for keeping this conflict.' : null;
  if (decision.status === undefined) return 'Choose the status to set.';
  if (decision.status !== null && !isStatus(decision.status)) return 'Choose a recognised status.';
  if (decision.status === GOOD && facts.goodBlocked) return 'Good stock is not valid for this batch.';
  return reason ? null : 'Give a reason for setting this status.';
}

/** Request body form of one complete decision. */
function serializeDecision(decision) {
  const reason = text(decision.reason).trim();
  if (decision.choice === 'use') return {choice: 'use'};
  if (decision.choice === 'keep') return reason ? {choice: 'keep', reason} : {choice: 'keep'};
  return {choice: 'set', status: decision.status, reason};
}

/** Review state for one check token. Owns every decision; nothing is chosen by default. */
class PlanReview {
  constructor(check, {pageSize = PAGE_SIZE} = {}) {
    if (!check || typeof check.token !== 'string' || !check.token || !Array.isArray(check.review)) {
      throw new Error('This check result has no review details. Check the returned file again.');
    }
    const seen = new Set();
    for (const row of check.review) {
      if (row == null || row.batch_index == null || seen.has(String(row.batch_index))) throw new Error('The check result repeats or omits a batch. Check the returned file again.');
      seen.add(String(row.batch_index));
    }
    this.check = check;
    this.token = check.token;
    this.pageSize = pageSize;
    this.rows = check.review.map((row, index) => ({index, key: String(row.batch_index), row, facts: rowFacts(row)}));
    this.decisions = new Map();
    this.query = '';
    this.filter = this.rows.some(r => r.facts.required) ? 'pending' : 'all';
    this.page = 0;
    this.expired = false;
    this.lastGroup = [];
  }

  entry(index) {
    const entry = this.rows[index];
    if (!entry) throw new Error('Unknown review row');
    return entry;
  }

  decision(index) {
    return this.decisions.get(index);
  }

  /** Record one choice; the earlier status and reason stay so switching back keeps typed text. */
  choose(index, choice) {
    const entry = this.entry(index);
    if (!entry.facts.required || !CHOICES.includes(choice)) throw new Error('Invalid review choice');
    if (choice === 'use' && entry.facts.useProblem) throw new Error(entry.facts.useProblem);
    this.decisions.set(index, {...this.decisions.get(index), choice});
    this.lastGroup = [];
  }

  /** undefined means no status chosen yet; null means an explicit Unclassified. */
  setStatus(index, status) {
    if (!this.entry(index).facts.required) throw new Error('Invalid review choice');
    if (status !== undefined && status !== null && !isStatus(status)) throw new Error('Choose a recognised status.');
    this.decisions.set(index, {...this.decisions.get(index), choice: 'set', status});
  }

  setReason(index, reason) {
    if (!this.entry(index).facts.required) throw new Error('Invalid review choice');
    this.decisions.set(index, {...this.decisions.get(index), reason: text(reason).slice(0, REASON_LIMIT)});
  }

  problem(index) {
    return decisionProblem(this.entry(index).facts, this.decisions.get(index));
  }

  requiredCount() {
    return this.rows.filter(r => r.facts.required).length;
  }

  pendingCount() {
    return this.rows.filter(r => r.facts.required && this.problem(r.index)).length;
  }

  /** Rows the grouped "Use proposed" action would decide: undecided, unconflicted and valid. */
  eligible() {
    return this.rows.filter(r => r.facts.groupEligible && !this.decisions.get(r.index)?.choice);
  }

  /** Explicit grouped approval. Returns how many rows it decided; Undo reverts only those. */
  useEligible() {
    const rows = this.eligible();
    for (const r of rows) this.decisions.set(r.index, {...this.decisions.get(r.index), choice: 'use'});
    this.lastGroup = rows.map(r => r.index);
    return rows.length;
  }

  undoGroup() {
    const undone = this.lastGroup.filter(index => this.decisions.get(index)?.choice === 'use');
    for (const index of undone) this.decisions.delete(index);
    this.lastGroup = [];
    return undone.length;
  }

  /** The token is no longer accepted by the server; nothing can be submitted with it. */
  expire() {
    this.expired = true;
  }

  ready() {
    return !this.expired && this.pendingCount() === 0;
  }

  matches(entry) {
    const {row, facts} = entry;
    if (this.filter === 'pending' && !(facts.required && this.problem(entry.index))) return false;
    if (this.filter === 'required' && !facts.required) return false;
    if (this.filter === 'conflicts' && !facts.conflict) return false;
    if (this.filter === 'plans' && !facts.planChanged) return false;
    const query = this.query.trim().toLowerCase();
    if (!query) return true;
    return [row.batch_index, row.before_status ?? 'Unclassified', row.proposed_status ?? 'Unclassified',
      row.before_plan, row.proposed_plan, row.issue, sourceText(row.source), row.note_proposed_status, row.note_proposed_plan]
      .some(value => value != null && String(value).toLowerCase().includes(query));
  }

  setFilter(filter) {
    if (!FILTERS[filter]) throw new Error('Unknown review filter');
    this.filter = filter;
    this.page = 0;
  }

  setQuery(query) {
    this.query = text(query);
    this.page = 0;
  }

  setPage(page) {
    this.page = Math.max(0, Math.floor(Number(page) || 0));
  }

  /** The current page of rows matching the filter and search; the page is clamped into range. */
  view() {
    const matching = this.rows.filter(entry => this.matches(entry));
    const pages = Math.max(1, Math.ceil(matching.length / this.pageSize));
    this.page = Math.min(this.page, pages - 1);
    const start = this.page * this.pageSize;
    return {items: matching.slice(start, start + this.pageSize), total: matching.length, page: this.page, pages, start};
  }

  /** Show one batch named by a server error. Returns false when it is not a review row. */
  reveal(key) {
    if (!this.rows.some(r => r.key === key)) return false;
    this.filter = 'all';
    this.query = key;
    this.page = 0;
    return true;
  }

  /** The accept request body. Throws rather than submit an incomplete or expired review. */
  payload() {
    if (this.expired) throw new Error('This check has expired. Check the returned file again.');
    const pending = this.pendingCount();
    if (pending) throw new Error(plural(pending, 'classification decision') + ' still needed.');
    const decisions = {};
    for (const r of this.rows) if (r.facts.required) decisions[r.key] = serializeDecision(this.decisions.get(r.index));
    return {token: this.token, decisions};
  }
}

/* ---- Markup. Every server value is escaped. ---- */

function statusMarkup(status) {
  if (status == null) return '<span class="pr-status is-blank">Unclassified</span>';
  if (!isStatus(status)) return `<span class="pr-status is-unknown">${esc(status)}<small>Unrecognised</small></span>`;
  return `<span class="pr-status">${esc(status)}</span>`;
}

function amountMarkup(value, unit) {
  const shown = amountText(value, unit);
  return shown == null ? `<span class="pr-amount is-missing">Unavailable <small>${unit}</small></span>`
    : `<span class="pr-amount">${esc(shown)} <small>${unit}</small></span>`;
}

/** Visible state of one decision cell, shared by first render and in-place updates. */
function decisionState(review, index) {
  const {facts} = review.entry(index);
  const decision = review.decision(index) || {};
  const problem = review.problem(index);
  let note = '';
  if (decision.choice === 'keep' && facts.keepNeedsReason) note = 'This batch stays a classification conflict. Settlement remains blocked until it is resolved.';
  else if (decision.choice === 'keep' && facts.unknownBefore) note = 'The unrecognised accepted status becomes Unclassified.';
  else if (!decision.choice && facts.useProblem) note = facts.useProblem;
  return {
    choice: decision.choice || null,
    status: decision.status === undefined ? '' : decision.status === null ? BLANK : decision.status,
    reason: text(decision.reason),
    showStatus: decision.choice === 'set',
    showReason: decision.choice === 'set' || (decision.choice === 'keep' && facts.keepNeedsReason),
    message: decision.choice ? problem || note : note,
    problem: !!(decision.choice && problem),
    decided: !!decision.choice && !problem,
  };
}

function decisionMarkup(review, entry) {
  const {index, key, facts} = entry;
  if (!facts.required) {
    const what = entry.row.note_proposed_status != null || entry.row.note_proposed_plan != null ? 'Draft note shown for reference; not applied.'
      : facts.planChanged ? 'Plan remark is accepted with this revision.' : 'Shown for reference.';
    return `<span class="pr-none">No decision needed</span><small class="pr-row-note">${what}</small>`;
  }
  const state = decisionState(review, index), name = 'pr-choice-' + index, label = esc(key);
  const radio = (value, caption, disabled = false) => `<label class="pr-option${disabled ? ' is-disabled' : ''}"><input type="radio" name="${name}" value="${value}" data-choice data-i="${index}"`
    + `${state.choice === value ? ' checked' : ''}${disabled ? ' disabled' : ''}>${caption}</label>`;
  const options = [['', 'Choose status…'], ...STATUSES.map(s => [s, s]), [BLANK, 'Unclassified (blank)']].map(([value, caption]) => {
    const blocked = value === GOOD && facts.goodBlocked;
    return `<option value="${esc(value)}"${state.status === value ? ' selected' : ''}${blocked ? ' disabled' : ''}>${esc(caption)}${blocked ? ' — not valid with this exposure' : ''}</option>`;
  }).join('');
  return `<fieldset class="pr-choice${state.problem ? ' is-problem' : ''}${state.decided ? ' is-decided' : ''}" data-i="${index}"><legend class="sr-only">Decision for batch ${label}</legend>`
    + `<div class="pr-options">${radio('keep', facts.keepLabel)}${radio('use', 'Use proposed', !!facts.useProblem)}${radio('set', 'Set status')}</div>`
    + `<select data-role="status" data-i="${index}" aria-label="Status to set for batch ${label}"${state.showStatus ? '' : ' hidden'}>${options}</select>`
    + `<input type="text" class="pr-reason" data-role="reason" data-i="${index}" maxlength="${REASON_LIMIT}" value="${esc(state.reason)}" placeholder="Reason (required)" aria-label="Reason for batch ${label}"${state.showReason ? '' : ' hidden'}>`
    + `<small class="pr-row-note${state.problem ? ' is-problem' : ''}" id="pr-note-${index}" aria-live="polite">${esc(state.message)}</small></fieldset>`;
}

function provenanceMarkup(row) {
  const notes = [];
  if (row.note_proposed_status != null) notes.push('Draft note suggested status: ' + (row.note_proposed_status || 'Unclassified'));
  if (row.note_proposed_plan != null) notes.push('Draft note suggested a different plan');
  return `<span>${esc(sourceText(row.source))}</span>` + notes.map(n => `<small>${esc(n)}</small>`).join('');
}

function planMarkup(plan, other) {
  if (text(plan) === text(other)) return '';
  return plan == null ? '<small class="pr-plan is-blank">Plan: blank</small>'
    : `<small class="pr-plan" title="${esc(plan)}">Plan: ${esc(String(plan).length > 80 ? String(plan).slice(0, 79) + '…' : plan)}</small>`;
}

function rowMarkup(review, entry) {
  const {row, facts} = entry;
  const kind = facts.unknownProposal ? 'Unrecognised status' : KINDS[row.change_kind] || (facts.required ? 'Status change' : 'Plan remark change');
  const issue = row.issue ? `<span class="pr-issue${facts.conflict ? ' is-conflict' : ''}">${esc(row.issue)}</span>` : '<span class="pr-issue is-none">None</span>';
  return `<tr data-i="${entry.index}" class="${facts.conflict ? 'is-conflict' : ''}"><th scope="row"><span class="pr-batch">${esc(row.batch_index)}</span><small>${esc(kind)}</small></th>`
    + `<td>${statusMarkup(row.before_status ?? null)}${planMarkup(row.before_plan, row.proposed_plan)}</td>`
    + `<td>${statusMarkup(row.proposed_status ?? null)}${planMarkup(row.proposed_plan, row.before_plan)}</td>`
    + `<td class="pr-amounts">${amountMarkup(row.exposure_bdt, 'BDT')}${amountMarkup(row.exposure_kl, 'KL')}</td>`
    + `<td class="pr-source">${provenanceMarkup(row)}</td><td>${issue}</td><td class="pr-decision">${decisionMarkup(review, entry)}</td></tr>`;
}

function pagerMarkup(view) {
  if (!view.total) return '<p class="pr-page-info">No rows match.</p>';
  const first = view.start + 1, last = view.start + view.items.length;
  return `<button type="button" class="btn sm" data-page="${view.page - 1}" data-dir="previous"${view.page ? '' : ' disabled'}>Previous</button>`
    + `<span class="pr-page-info">${count(first)}–${count(last)} of ${count(view.total)} · page ${count(view.page + 1)} of ${count(view.pages)}</span>`
    + `<button type="button" class="btn sm" data-page="${view.page + 1}" data-dir="next"${view.page + 1 < view.pages ? '' : ' disabled'}>Next</button>`;
}

function rowsMarkup(review, view = review.view()) {
  if (!view.items.length) return `<tr class="pr-empty"><td colspan="7">${review.query ? 'No reviewed rows match this search.' : review.filter === 'pending' ? 'Every classification row has a decision.' : 'No rows in this view.'}</td></tr>`;
  return view.items.map(entry => rowMarkup(review, entry)).join('');
}

function pendingText(review) {
  const required = review.requiredCount(), pending = review.pendingCount();
  if (review.expired) return 'This check has expired. Check the returned file again to continue.';
  if (!required) return 'No classification decisions are needed.';
  return pending ? `${plural(pending, 'classification decision')} still needed, of ${count(required)}.` : `All ${count(required)} classification decisions are complete.`;
}

function groupLabel(review) {
  const eligible = review.eligible().length;
  return eligible ? `Use proposed for ${plural(eligible, 'eligible row')}` : 'No undecided rows are eligible for Use proposed';
}

function listPreview(items, line) {
  const shown = items.slice(0, LIST_PREVIEW).map(item => `<li>${line(item)}</li>`).join('');
  const more = items.length > LIST_PREVIEW ? `<li class="pr-more">and ${count(items.length - LIST_PREVIEW)} more</li>` : '';
  return `<ul class="pr-list">${shown}${more}</ul>`;
}

function noticesMarkup(check) {
  const notices = [];
  const protectedRows = Array.isArray(check.protected_changes_list) ? check.protected_changes_list : [];
  if (check.protected_changes) {
    notices.push(`<details class="plan-notice is-warn"><summary>${plural(check.protected_changes, 'protected cell')} edited in the workbook will be ignored.</summary>`
      + '<p>Only action_plan and mitigation_status are taken from the returned file. Calculated figures stay as frozen in this run.</p>'
      + listPreview(protectedRows, c => `${esc(c.batch_index)} · ${esc(c.column)}: ${esc(c.before ?? 'blank')} → ${esc(c.returned ?? 'blank')}`) + '</details>');
  }
  if (check.unrecognised_values?.length) {
    notices.push(`<p class="plan-notice is-warn">Unrecognised statuses in the file: ${esc(check.unrecognised_values.join(', '))}. Each affected batch needs a recognised status or an explicit keep.</p>`);
  }
  const routine = check.routine_plan_edits || {count: 0, rows: []};
  if (routine.count) {
    notices.push(`<details class="plan-notice plan-routine"><summary>${plural(routine.count, 'action plan remark')} will be updated. These are routine and need no decision.</summary>`
      + listPreview(routine.rows || [], r => `<b>${esc(r.batch_index)}</b>: ${r.before_plan == null ? '<i>blank</i>' : esc(r.before_plan)} → ${r.proposed_plan == null ? '<i>blank</i>' : esc(r.proposed_plan)}`)
      + '<p>Choose “Plan remark changes” below to page through every change.</p></details>');
  }
  return notices.join('');
}

/** Complete review dialog body for one check. */
function reviewMarkup(review, filename = '') {
  const check = review.check;
  const conflicts = review.rows.filter(r => r.facts.conflict).length;
  const chips = [
    [plural(check.batches_matched, 'batch', 'batches') + ' matched', ''],
    [plural(review.requiredCount(), 'classification decision') + ' needed', review.requiredCount() ? 'is-next' : ''],
    [plural(conflicts, 'conflict'), conflicts ? 'is-bad' : ''],
    [plural(check.blank_statuses, 'blank status', 'blank statuses'), ''],
    [plural(check.blank_remarks, 'blank remark'), ''],
  ].map(([label, cls]) => `<span class="pr-chip ${cls}">${esc(label)}</span>`).join('');
  const filters = Object.entries(FILTERS).map(([value, label]) => `<option value="${value}"${review.filter === value ? ' selected' : ''}>${label}</option>`).join('');
  const view = review.view();
  return `<div class="plan-review">${filename ? `<p class="pr-file">${esc(filename)}</p>` : ''}<div class="plan-review-summary">${chips}</div>`
    + '<p class="pr-lede">Compare each batch’s accepted classification with the returned proposal. Amounts are the frozen figures of this run. Nothing is selected for you; accept is available once every classification row has a valid decision.</p>'
    + noticesMarkup(check)
    + `<div class="plan-review-tools"><label class="pr-search"><span>Search</span><input type="search" id="prSearch" value="${esc(review.query)}" placeholder="Batch, status, remark or issue"></label>`
    + `<label class="pr-filter"><span>Show</span><select id="prFilter">${filters}</select></label>`
    + `<button type="button" class="btn sm" id="prGroupUse"${review.eligible().length ? '' : ' disabled'}>${esc(groupLabel(review))}</button>`
    + `<button type="button" class="btn sm ghost" id="prUndoGroup"${review.lastGroup.length ? '' : ' hidden'}>Undo</button></div>`
    + `<p class="pr-pending${review.pendingCount() ? ' is-pending' : ''}" id="prPending" role="status" aria-live="polite">${esc(pendingText(review))}</p>`
    + '<div class="plan-review-scroll"><table class="plan-review-table"><caption class="sr-only">Returned classifications needing review</caption><thead><tr>'
    + '<th scope="col">Batch</th><th scope="col">Accepted</th><th scope="col">Proposed</th><th scope="col">Frozen exposure</th><th scope="col">Provenance</th><th scope="col">Issue</th><th scope="col">Decision</th>'
    + `</tr></thead><tbody id="prRows">${rowsMarkup(review, view)}</tbody></table></div>`
    + `<nav class="plan-review-pager" id="prPager" aria-label="Review pages">${pagerMarkup(view)}</nav></div>`;
}

/* ---- Failure advice: stale or replaced checks need a fresh file, never a forced accept. ---- */

/** {kind, advice} for a server error: 'export' needs a fresh download, 'recheck' needs a new check. */
function failureAdvice(message) {
  const m = text(message);
  if (/download a fresh|different run|identity was changed|untagged/i.test(m)) {
    return {kind: 'export', advice: 'Download a fresh action plan input file from this run, copy the returned entries into it, then check it again.'};
  }
  if (/check (the file|it) again|plan check has expired|run changed during upload/i.test(m)) {
    return {kind: 'recheck', advice: 'Nothing was published. Check the returned file again to start a fresh review.'};
  }
  return {kind: null, advice: ''};
}

/** Batch named at the end of a server decision error ("…: <batch_index>"), when it is a review row. */
function errorBatch(message, review) {
  const m = /:\s*([^:]+)$/.exec(text(message));
  const key = m && m[1].trim();
  return key && review.rows.some(r => r.key === key) ? key : null;
}

/* ---- Settlement summary ---- */

function unitCoverage(units, unit, label) {
  const u = units?.[unit];
  if (!u) return '';
  return `<dt>${label} known</dt><dd>${count(u.known_rows)} batches${u.missing_rows ? ` <span class="pr-missing">· ${count(u.missing_rows)} unavailable</span>` : ''}</dd>`;
}

/** Settlement dialog body. Conflicts are a blocker the server also enforces. */
function settlementMarkup(check) {
  const coverage = check.coverage || {}, conflicts = Number(check.conflicts || 0);
  const unknown = Number(coverage.unknown_status_rows || 0);
  const month = /^\d{4}-\d{2}$/.test(check.month || '')
    ? new Date(check.month + '-01T00:00:00Z').toLocaleDateString('en-GB', {month: 'long', year: 'numeric', timeZone: 'UTC'}) : text(check.month);
  const rows = Array.isArray(check.conflict_rows) ? check.conflict_rows : [];
  const blocker = conflicts ? `<div class="plan-blocker" role="alert"><b>Settlement is blocked by ${plural(conflicts, 'Good stock classification conflict')}.</b>`
    + '<p>These batches are labelled Good stock, but their frozen exposure is positive, unavailable or based on incomplete inputs. Upload a revised action plan that resolves them, then settle.</p>'
    + listPreview(rows, r => `<b>${esc(r.batch_index)}</b>: ${esc(r.classification_issue || 'Classification conflict')}`) + '</div>' : '';
  return `${blocker}<p><b>${esc(month)}</b> · ${plural(check.batches, 'batch', 'batches')} · ${count(check.without_status)} Unclassified${unknown ? ` (${count(unknown)} with an unrecognised status)` : ''}.</p>`
    + `<dl class="plan-checks plan-coverage">${unitCoverage(coverage.units, 'bdt', 'Exposure in BDT')}${unitCoverage(coverage.units, 'kl', 'Exposure in KL')}`
    + `<dt>Classification conflicts</dt><dd>${count(conflicts)}</dd></dl>`
    + '<p>Unavailable amounts are not counted as zero. Settling publishes the frozen snapshot to history and archives other runs for this month.</p>';
}

/* ---- Browser binding ---- */

/** Bind a review to its rendered body. Decisions update rows in place so focus and typed text stay. */
function mountReview(container, review, {filename = '', onChange = () => {}, announce = () => {}} = {}) {
  container.html = reviewMarkup(review, filename);
  const q = selector => container.querySelector(selector);
  function summary() {
    const pending = q('#prPending');
    pending.textContent = pendingText(review);
    pending.classList.toggle('is-pending', !!review.pendingCount());
    const group = q('#prGroupUse');
    group.textContent = groupLabel(review);
    group.disabled = review.expired || !review.eligible().length;
    q('#prUndoGroup').hidden = !review.lastGroup.length;
    onChange();
  }
  function syncRow(index) {
    const cell = container.querySelector(`fieldset.pr-choice[data-i="${index}"]`);
    if (!cell) return;
    const state = decisionState(review, index);
    cell.querySelectorAll('input[data-choice]').forEach(input => {input.checked = input.value === state.choice;});
    const select = cell.querySelector('[data-role="status"]'), reason = cell.querySelector('[data-role="reason"]');
    select.hidden = !state.showStatus;
    select.value = state.status;
    reason.hidden = !state.showReason;
    if (reason.value !== state.reason) reason.value = state.reason;
    const note = cell.querySelector('.pr-row-note');
    note.textContent = state.message;
    note.classList.toggle('is-problem', state.problem);
    cell.classList.toggle('is-problem', state.problem);
    cell.classList.toggle('is-decided', state.decided);
  }
  function draw() {
    const view = review.view();
    q('#prRows').html = rowsMarkup(review, view);
    q('#prPager').html = pagerMarkup(view);
    q('#prFilter').value = review.filter;
    if (q('#prSearch').value !== review.query) q('#prSearch').value = review.query;
    summary();
  }
  const index = el => Number(el.dataset.i);
  container.addEventListener('change', event => {
    const el = event.target;
    if (el.matches('input[data-choice]')) {
      // Focus stays on the radio: arrow keys also fire change, and moving focus into the status
      // select would let the next arrow press pick a status unintentionally.
      review.choose(index(el), el.value);
      syncRow(index(el));
    } else if (el.matches('select[data-role="status"]')) {
      review.setStatus(index(el), el.value === '' ? undefined : el.value === BLANK ? null : el.value);
      syncRow(index(el));
    } else if (el.id === 'prFilter') {
      review.setFilter(el.value);
      draw();
      return;
    } else return;
    summary();
  });
  container.addEventListener('input', event => {
    const el = event.target;
    if (el.matches('input[data-role="reason"]')) {
      review.setReason(index(el), el.value);
      syncRow(index(el));
      summary();
    } else if (el.id === 'prSearch') {
      review.setQuery(el.value);
      draw();
    }
  });
  container.addEventListener('click', event => {
    const pageButton = event.target.closest('[data-page]');
    if (pageButton && !pageButton.disabled) {
      const direction = pageButton.dataset.dir;
      review.setPage(pageButton.dataset.page);
      draw();
      q('.plan-review-scroll').scrollTop = 0;
      // Keep keyboard focus on the pager; at the last page the same button is disabled, so use the other.
      (q(`#prPager [data-dir="${direction}"]:not([disabled])`) || q('#prPager [data-dir]:not([disabled])'))?.focus();
    } else if (event.target.closest('#prGroupUse')) {
      const n = review.useEligible();
      draw();
      announce(`Use proposed applied to ${plural(n, 'row')}. Conflicts and unrecognised statuses still need individual decisions.`);
    } else if (event.target.closest('#prUndoGroup')) {
      const n = review.undoGroup();
      draw();
      announce(`Removed the grouped choice from ${plural(n, 'row')}.`);
    }
  });
  return {draw, summary};
}

const api = {
  GOOD, STATUSES, CHOICES, FILTERS, BLANK, PAGE_SIZE, PlanReview,
  rowFacts, decisionProblem, serializeDecision, amountText, sourceText,
  reviewMarkup, rowsMarkup, rowMarkup, pagerMarkup, settlementMarkup, failureAdvice, errorBatch, mountReview,
};
root.FSNEPlanReview = api;
if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
