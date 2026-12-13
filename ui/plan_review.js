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
const CONFLICT_STATUSES = Object.freeze(['Actionable', 'Not actionable', 'Incorrect Stock']);
const GOOD_PLAN_PLACEHOLDERS = new Set(['rsl>10m_good stock', 'good stock', 'good']);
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
const CONFLICT_FILTERS = Object.freeze({
  all: 'All conflicts',
  pending: 'Needs a decision',
  decided: 'Decided',
});
const SOURCES = {
  returned: 'Returned workbook', accepted: 'Accepted plan', calculated: 'Calculated from report',
  previous_exact: 'Carried from last month', previous_fallback: 'Carried from last month (matched batch)',
  legacy_provisional: 'Legacy provisional', source_unavailable: 'Source unavailable',
  blank: 'No earlier entry', notes: 'Draft note',
};
const KINDS = {classification: 'Status change', cleared: 'Status cleared', conflict: 'Classification conflict', plan: 'Plan remark change'};

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const count = n => Number(n || 0).toLocaleString('en-GB');
const plural = (n, one, many = one + 's') => count(n) + ' ' + (n === 1 ? one : many);
const isStatus = status => STATUSES.includes(status);
const isGoodPlanPlaceholder = value => typeof value === 'string' && GOOD_PLAN_PLACEHOLDERS.has(value.trim().toLowerCase());
const text = value => value == null ? '' : String(value);
const clip = (value, max = 72) => {
  const s = String(value);
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
};

/** Display text for a source label such as "previous_exact+notes". */
function sourceText(source) {
  if (!source) return 'Source unavailable';
  return String(source).split('+').map(part => SOURCES[part] || part).join(' + ');
}

/** Parse finite numeric values without trimming padded strings (matching Polars strict float casts). */
function strictNumber(value) {
  if (value == null || typeof value === 'boolean') return null;
  if (typeof value === 'string') {
    if (!value || value !== value.trim()) return null;
  }
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** Frozen amount for display: null when unavailable. A nonzero amount never displays as zero. */
function amountText(value, unit) {
  const amount = strictNumber(value);
  if (amount == null) return null;
  const digits = unit === 'KL' ? 3 : 0, smallest = 10 ** -digits;
  const format = n => n.toLocaleString('en-GB', {maximumFractionDigits: digits});
  if (amount > 0 && amount < smallest) return '< ' + format(smallest);
  if (amount < 0 && amount > -smallest) return '> −' + format(smallest);
  return (amount < 0 ? '−' : '') + format(Math.abs(amount));
}

/** Display text for frozen rsl_days: null/fallback when absent, 'Invalid RSL' when non-numeric. */
function rslText(value, fallbackGroup = null) {
  if (value == null || (typeof value === 'string' && !value.trim())) return fallbackGroup ? String(fallbackGroup) : null;
  const n = strictNumber(value);
  if (n == null) return 'Invalid RSL';
  return `${count(n)}d RSL`;
}

/** True when a Good stock label would contradict these frozen exposure amounts (nonzero or unavailable). */
function exposureAtRisk(row) {
  return [row.exposure_bdt, row.exposure_kl].some(v => {
    const n = strictNumber(v);
    return n == null || n !== 0;
  });
}

/** What the reviewer may choose for one server review row. Derived only from the server's row. */
function rowFacts(row) {
  const before = row.before_status ?? null, proposed = row.proposed_status ?? null;
  const conflict = row.classification_conflict === true;
  const unknownBefore = before != null && !isStatus(before);
  const unknownProposal = proposed != null && !isStatus(proposed);
  // Prefer the server's authoritative Good-eligibility flag when present; fall back to
  // conflict/exposure heuristics only for thin rows lacking good_valid.
  const goodBlocked = row.good_valid === false
    || (row.good_valid !== true && ((conflict && (before === GOOD || proposed === GOOD)) || exposureAtRisk(row)));
  let useProblem = null;
  if (unknownProposal) useProblem = `“${proposed}” is not a recognised status. Keep the accepted status or set one.`;
  else if (proposed === GOOD && goodBlocked) useProblem = 'Good stock is not valid for this batch: ' + (row.issue || 'its exposure is positive or unavailable') + '.';
  const required = row.requires_resolution === true;
  return {
    required, conflict, unknownBefore, unknownProposal, goodBlocked, useProblem,
    keepNeedsReason: conflict && before === GOOD,
    keepLabel: unknownBefore ? 'Keep as Unclassified' : 'Keep accepted',
    planChanged: text(row.before_plan) !== text(row.proposed_plan),
    // Routine changes and valid conflict resolutions are approved by separate explicit grouped actions.
    // Unresolved conflicts and unrecognised statuses still carry useProblem and need individual decisions.
    groupEligible: required && !conflict && !useProblem,
    conflictResolvable: required && conflict && !useProblem,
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

  hasStartedDecision(index) {
    const d = this.decisions.get(index);
    return !!d && (!!d.choice || d.status !== undefined || text(d.reason).trim().length > 0);
  }

  matching() {
    return this.rows.filter(entry => this.matches(entry));
  }

  isFiltered() {
    return !!(this.query.trim() || !['all', 'pending', 'required'].includes(this.filter));
  }

  /** Rows the grouped "Use proposed" action would decide: matching, untouched, unconflicted and valid. */
  eligible() {
    return this.matching().filter(r => r.facts.groupEligible && !this.hasStartedDecision(r.index));
  }

  /** Explicit grouped approval. Returns how many rows it decided; Undo reverts only those. */
  useEligible() {
    const rows = this.eligible();
    for (const r of rows) this.decisions.set(r.index, {...this.decisions.get(r.index), choice: 'use'});
    this.lastGroup = rows.map(r => r.index);
    return rows.length;
  }

  /** Conflict rows whose returned status validly resolves the conflict, matching and untouched. */
  resolvableConflicts() {
    return this.matching().filter(r => r.facts.conflictResolvable && !this.hasStartedDecision(r.index));
  }

  /** True when this check includes any valid conflict resolutions (decided or undecided). */
  hasResolvableConflicts() {
    return this.rows.some(r => r.facts.conflictResolvable);
  }

  /** Explicit grouped approval for valid conflict resolutions. Undo reverts only those. */
  useConflictResolutions() {
    const rows = this.resolvableConflicts();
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
    const hasSuggest = Object.prototype.hasOwnProperty.call(row, 'suggested_status');
    return [row.batch_index, row.before_status ?? 'Unclassified', row.proposed_status ?? 'Unclassified',
      row.before_plan, row.proposed_plan, row.issue, sourceText(row.source), row.note_proposed_status, row.note_proposed_plan,
      row.suggested_status, hasSuggest && row.suggested_status == null ? 'insufficient evidence' : null,
      row.lm_mitigation_status, row.lm_action_plan, rslText(row.rsl_days), row.rsl_days != null ? `${row.rsl_days}d` : null,
      row.exposure_bdt, row.exposure_kl, row.lnd_fc_bdt, row.lnd_fc_kl,
      amountText(row.exposure_bdt, 'BDT'), amountText(row.exposure_kl, 'KL'),
      amountText(row.lnd_fc_bdt, 'BDT'), amountText(row.lnd_fc_kl, 'KL')]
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
    const matching = this.matching();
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

function exactAmountTitle(value, unit) {
  const n = strictNumber(value);
  if (n == null) return '';
  return `${String(n)} ${unit}`;
}

function amountMarkup(value, unit) {
  const shown = amountText(value, unit);
  if (shown == null) return `<span class="pr-amount is-missing">Unavailable <small>${unit}</small></span>`;
  const n = strictNumber(value);
  const approx = shown.startsWith('< ') || shown.startsWith('> ')
    || Number(shown.replace(/,/g, '').replace('−', '-')) !== n;
  const title = approx ? ` title="${esc(exactAmountTitle(value, unit))}"` : '';
  return `<span class="pr-amount"${title}>${esc(shown)} <small>${unit}</small></span>`;
}

function lmReferenceMarkup(status, plan, {always = false, fallback = false} = {}) {
  if (!always && status == null && !plan) return '';
  const label = status == null ? '—' : esc(status);
  const planPart = plan ? ` · Plan: ${esc(clip(plan, 56))}` : '';
  const heading = fallback ? 'Last month (matched batch, not exact)' : 'Last month';
  const titleText = fallback
    ? (plan ? `Matched batch (not exact batch_index) · ${plan}` : 'Saved matched-batch fallback, not an exact batch_index match')
    : (plan ? plan : status == null ? 'No last-month classification' : '');
  const title = titleText ? ` title="${esc(titleText)}"` : '';
  return `<small class="pr-lm${fallback ? ' is-fallback' : ''}"${title}>${heading}: ${label}${planPart}</small>`;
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
  const hasLm = Object.prototype.hasOwnProperty.call(row, 'lm_mitigation_status')
    || Object.prototype.hasOwnProperty.call(row, 'lm_action_plan');
  return `<span>${esc(sourceText(row.source))}</span>`
    + notes.map(n => `<small>${esc(n)}</small>`).join('')
    + lmReferenceMarkup(row.lm_mitigation_status ?? null, row.lm_action_plan ?? null, {always: hasLm, fallback: row.lm_fallback === true});
}

function planMarkup(plan, other) {
  if (text(plan) === text(other)) return '';
  return plan == null ? '<small class="pr-plan is-blank">Plan: blank</small>'
    : `<small class="pr-plan" title="${esc(plan)}">Plan: ${esc(clip(plan, 80))}</small>`;
}

function rowMarkup(review, entry) {
  const {row, facts} = entry;
  const kind = facts.unknownProposal ? 'Unrecognised status' : KINDS[row.change_kind] || (facts.required ? 'Status change' : 'Plan remark change');
  const rslLabel = rslText(row.rsl_days);
  const rslMeta = rslLabel ? ` · ${rslLabel}` : '';
  const hasLnd = Object.prototype.hasOwnProperty.call(row, 'lnd_fc_bdt') || Object.prototype.hasOwnProperty.call(row, 'lnd_fc_kl');
  const amounts = hasLnd ? riskAmountsMarkup(row) : amountMarkup(row.exposure_bdt, 'BDT') + amountMarkup(row.exposure_kl, 'KL');
  const issue = row.issue ? `<span class="pr-issue${facts.conflict ? ' is-conflict' : ''}">${esc(row.issue)}</span>` : '<span class="pr-issue is-none">None</span>';
  const hasSuggest = Object.prototype.hasOwnProperty.call(row, 'suggested_status');
  const suggest = isStatus(row.suggested_status)
    ? `<span class="pr-suggest-chip">Rule A: ${esc(row.suggested_status)}</span>`
    : hasSuggest
      ? '<span class="pr-suggest-chip is-blank">Rule A: Insufficient evidence</span>'
      : '';
  return `<tr data-i="${entry.index}" class="${facts.conflict ? 'is-conflict' : ''}"><th scope="row"><span class="pr-batch">${esc(row.batch_index)}</span><small>${esc(kind)}${esc(rslMeta)}</small></th>`
    + `<td>${statusMarkup(row.before_status ?? null)}${planMarkup(row.before_plan, row.proposed_plan)}</td>`
    + `<td>${statusMarkup(row.proposed_status ?? null)}${planMarkup(row.proposed_plan, row.before_plan)}</td>`
    + `<td class="pr-amounts">${amounts}</td>`
    + `<td class="pr-source">${provenanceMarkup(row)}</td><td>${issue}${suggest}</td><td class="pr-decision">${decisionMarkup(review, entry)}</td></tr>`;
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

function bulkScopeText(targets, view, filtered, one, many = one + 's') {
  const n = targets.length;
  const pageIndices = new Set(view.items.map(entry => entry.index));
  const offPage = targets.some(entry => !pageIndices.has(entry.index));
  const prefix = filtered ? 'matching ' : '';
  const noun = plural(n, prefix + one, prefix + many);
  return offPage ? `all ${noun} across pages` : noun;
}

function groupLabel(review) {
  const targets = review.eligible();
  if (!targets.length) {
    return review.isFiltered() ? 'No matching undecided rows are eligible for Use proposed' : 'No undecided rows are eligible for Use proposed';
  }
  return `Use proposed for ${bulkScopeText(targets, review.view(), review.isFiltered(), 'eligible row')}`;
}

function conflictGroupLabel(review) {
  const targets = review.resolvableConflicts();
  if (!targets.length) {
    return review.isFiltered() ? 'No matching undecided resolved conflicts' : 'No undecided resolved conflicts';
  }
  return `Use proposed for ${bulkScopeText(targets, review.view(), review.isFiltered(), 'resolved conflict')}`;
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
    + (review.hasResolvableConflicts()
      ? `<button type="button" class="btn sm" id="prGroupResolve"${review.resolvableConflicts().length ? '' : ' disabled'}>${esc(conflictGroupLabel(review))}</button>`
      : '')
    + `<button type="button" class="btn sm ghost" id="prUndoGroup"${review.lastGroup.length ? '' : ' hidden'}>Undo</button></div>`
    + `<p class="pr-pending${review.pendingCount() ? ' is-pending' : ''}" id="prPending" role="status" aria-live="polite">${esc(pendingText(review))}</p>`
    + '<div class="plan-review-scroll"><table class="plan-review-table"><caption class="sr-only">Returned classifications needing review</caption><thead><tr>'
    + '<th scope="col">Batch</th><th scope="col">Accepted</th><th scope="col">Proposed</th><th scope="col">Frozen risk</th><th scope="col">Provenance</th><th scope="col">Issue</th><th scope="col">Decision</th>'
    + `</tr></thead><tbody id="prRows">${rowsMarkup(review, view)}</tbody></table></div>`
    + `<nav class="plan-review-pager" id="prPager" aria-label="Review pages">${pagerMarkup(view)}</nav></div>`;
}

/* ---- Failure advice: stale or replaced checks need a fresh file, never a forced accept. ---- */

/** {kind, advice} for a server error: 'export' needs a fresh download, 'recheck' needs a new check,
 *  'refresh-conflicts' needs a fresh conflict list for the updated revision. */
function failureAdvice(message) {
  const m = text(message);
  if (/download a fresh|different run|identity was changed|untagged/i.test(m)) {
    return {kind: 'export', advice: 'Download a fresh action plan input file from this run, copy the returned entries into it, then check it again.'};
  }
  if (/check (the file|it) again|plan check has expired|run changed during upload/i.test(m)) {
    return {kind: 'recheck', advice: 'Nothing was published. Check the returned file again to start a fresh review.'};
  }
  if (/changed while you were reviewing|refresh conflicts/i.test(m)) {
    return {kind: 'refresh-conflicts', advice: 'Nothing was published. Refresh conflicts to load the latest revision.'};
  }
  return {kind: null, advice: ''};
}

/** Batch named at the end of a server decision error ("…: <batch_index>"), when it is a review row. */
function errorBatch(message, review) {
  const m = /:\s*([^:]+)$/.exec(text(message));
  const key = m && m[1].trim();
  return key && review.rows.some(r => r.key === key) ? key : null;
}

/* ---- In-app conflict resolver ---- */

/** Sparse in-app resolution state for one published snapshot revision. Nothing is preselected. */
class ConflictResolver {
  constructor(data, {pageSize = PAGE_SIZE} = {}) {
    if (!data || typeof data.revision !== 'string' || !data.revision || !Array.isArray(data.rows)) {
      throw new Error('This conflict response has no row details. Refresh conflicts and try again.');
    }
    const seen = new Set();
    for (const row of data.rows) {
      if (row == null || row.batch_index == null || seen.has(String(row.batch_index))) {
        throw new Error('The conflict response repeats or omits a batch. Refresh conflicts and try again.');
      }
      seen.add(String(row.batch_index));
    }
    this.data = data;
    this.revision = data.revision;
    this.pageSize = pageSize;
    this.rows = data.rows.map((row, index) => ({index, key: String(row.batch_index), row}));
    this.decisions = new Map();
    this.query = '';
    this.filter = 'all';
    this.issueFilter = '';
    this.page = 0;
    this.expired = false;
    this.lastBulk = [];
  }

  entry(index) {
    const entry = this.rows[index];
    if (!entry) throw new Error('Unknown conflict row');
    return entry;
  }

  decision(index) {
    return this.decisions.get(index);
  }

  issues() {
    return [...new Set(this.rows.map(r => r.row.issue).filter(Boolean))];
  }

  setStatus(index, status) {
    this.entry(index);
    if (status !== undefined && status !== null && !CONFLICT_STATUSES.includes(status)) {
      throw new Error('Choose a valid non-Good status or Unclassified.');
    }
    const prev = this.decisions.get(index) || {};
    if (status === undefined && !text(prev.reason).trim()) this.decisions.delete(index);
    else this.decisions.set(index, {...prev, status});
    this.lastBulk = [];
  }

  setReason(index, reason) {
    this.entry(index);
    const trimmed = text(reason).slice(0, REASON_LIMIT);
    const prev = this.decisions.get(index) || {};
    if (prev.status === undefined && !trimmed.trim()) this.decisions.delete(index);
    else this.decisions.set(index, {...prev, reason: trimmed});
    this.lastBulk = [];
  }

  problem(index) {
    this.entry(index);
    const d = this.decisions.get(index);
    if (!d) return null;
    const reason = text(d.reason).trim();
    if (d.status === undefined && !reason) return null;
    if (d.status === undefined) return 'Choose a status or clear the reason.';
    if (d.status !== null && !CONFLICT_STATUSES.includes(d.status)) return 'Choose a valid non-Good status or Unclassified.';
    return reason ? null : 'Give a reason for this resolution.';
  }

  isDecided(index) {
    const d = this.decisions.get(index);
    return !!d && d.status !== undefined && !this.problem(index);
  }

  /** True when the reviewer has completed or started editing this row (must not be silently overwritten by bulk). */
  hasStartedDecision(index) {
    const d = this.decisions.get(index);
    return !!d && (d.status !== undefined || text(d.reason).trim().length > 0);
  }

  decidedCount() {
    return this.rows.filter(r => this.isDecided(r.index)).length;
  }

  incompleteCount() {
    return this.rows.filter(r => this.problem(r.index)).length;
  }

  remainingCount() {
    return this.rows.length - this.decidedCount();
  }

  ready() {
    return !this.expired && this.decidedCount() > 0 && this.incompleteCount() === 0;
  }

  expire() {
    this.expired = true;
  }

  matches(entry) {
    const {row} = entry;
    if (this.filter === 'pending' && this.isDecided(entry.index)) return false;
    if (this.filter === 'decided' && !this.isDecided(entry.index)) return false;
    if (this.issueFilter && row.issue !== this.issueFilter) return false;
    const query = this.query.trim().toLowerCase();
    if (!query) return true;
    return [row.batch_index, row.town, row.brand, row.material_desc, row.rsl_group,
      rslText(row.rsl_days, row.rsl_group), row.rsl_days != null ? `${row.rsl_days}d` : null,
      row.lm_mitigation_status, row.lm_action_plan, row.current_status, row.action_plan,
      row.source ? sourceText(row.source) : null,
      Array.isArray(row.missing_inputs) ? row.missing_inputs.join(' ') : null,
      Array.isArray(row.invalid_inputs) ? row.invalid_inputs.join(' ') : null,
      row.issue, row.suggested_status, row.suggested_status == null ? 'insufficient evidence' : null,
      row.exposure_bdt, row.exposure_kl, row.lnd_fc_bdt, row.lnd_fc_kl,
      amountText(row.exposure_bdt, 'BDT'), amountText(row.exposure_kl, 'KL'),
      amountText(row.lnd_fc_bdt, 'BDT'), amountText(row.lnd_fc_kl, 'KL')]
      .some(value => value != null && String(value).toLowerCase().includes(query));
  }

  isFiltered() {
    return !!(this.query.trim() || this.issueFilter || this.filter === 'decided');
  }

  matching() {
    return this.rows.filter(entry => this.matches(entry));
  }

  undecidedMatching() {
    return this.matching().filter(entry => !this.hasStartedDecision(entry.index));
  }

  undecidedSuggested() {
    return this.undecidedMatching().filter(entry => CONFLICT_STATUSES.includes(entry.row.suggested_status));
  }

  hasAnySuggested() {
    return this.rows.some(entry => CONFLICT_STATUSES.includes(entry.row.suggested_status));
  }

  applySuggested(reason) {
    const clean = text(reason).trim().slice(0, REASON_LIMIT);
    if (!clean) throw new Error('Give a shared reason before applying a bulk resolution.');
    const targets = this.undecidedSuggested();
    this.lastBulk = targets.map(entry => ({
      index: entry.index,
      prev: this.decisions.has(entry.index) ? {...this.decisions.get(entry.index)} : null,
    }));
    for (const entry of targets) this.decisions.set(entry.index, {status: entry.row.suggested_status, reason: clean});
    return targets.length;
  }

  applyBulkStatus(status, reason) {
    if (status !== null && !CONFLICT_STATUSES.includes(status)) {
      throw new Error('Choose a valid status or Unclassified.');
    }
    const clean = text(reason).trim().slice(0, REASON_LIMIT);
    if (!clean) throw new Error('Give a shared reason before applying a bulk resolution.');
    const targets = this.undecidedMatching();
    this.lastBulk = targets.map(entry => ({
      index: entry.index,
      prev: this.decisions.has(entry.index) ? {...this.decisions.get(entry.index)} : null,
    }));
    for (const entry of targets) this.decisions.set(entry.index, {status, reason: clean});
    return {applied: targets.length, cleared: status === null ? targets.length : 0};
  }

  undoBulk() {
    const undone = this.lastBulk.length;
    for (const item of this.lastBulk) {
      if (item.prev) this.decisions.set(item.index, item.prev);
      else this.decisions.delete(item.index);
    }
    this.lastBulk = [];
    return undone;
  }

  setFilter(filter) {
    if (!CONFLICT_FILTERS[filter]) throw new Error('Unknown conflict filter');
    this.filter = filter;
    this.page = 0;
  }

  setIssueFilter(issue) {
    this.issueFilter = text(issue);
    this.page = 0;
  }

  setQuery(query) {
    this.query = text(query);
    this.page = 0;
  }

  setPage(page) {
    this.page = Math.max(0, Math.floor(Number(page) || 0));
  }

  view() {
    const matching = this.matching();
    const pages = Math.max(1, Math.ceil(matching.length / this.pageSize));
    this.page = Math.min(this.page, pages - 1);
    const start = this.page * this.pageSize;
    return {items: matching.slice(start, start + this.pageSize), total: matching.length, page: this.page, pages, start};
  }

  reveal(key) {
    if (!this.rows.some(r => r.key === key)) return false;
    this.filter = 'all';
    this.issueFilter = '';
    this.query = key;
    this.page = 0;
    return true;
  }

  payload() {
    if (this.expired) throw new Error('This run changed while you were reviewing. Refresh conflicts and try again.');
    const incomplete = this.incompleteCount();
    if (incomplete) throw new Error(plural(incomplete, 'conflict row') + ' has an incomplete resolution.');
    const decisions = {};
    for (const r of this.rows) {
      if (this.isDecided(r.index)) {
        const d = this.decisions.get(r.index);
        decisions[r.key] = {status: d.status, reason: text(d.reason).trim()};
      }
    }
    if (!Object.keys(decisions).length) throw new Error('Choose at least one conflict resolution.');
    return {revision: this.revision, decisions};
  }
}

function riskAmountsMarkup(row) {
  const exp = amountMarkup(row.exposure_bdt, 'BDT') + amountMarkup(row.exposure_kl, 'KL');
  const lnd = amountMarkup(row.lnd_fc_bdt, 'BDT') + amountMarkup(row.lnd_fc_kl, 'KL');
  return `<div class="pr-exp">${exp}</div><div class="pr-lnd"><small>LND:</small> ${lnd}</div>`;
}

function conflictRowState(resolver, index) {
  const d = resolver.decision(index) || {};
  const problem = resolver.problem(index);
  const decided = resolver.isDecided(index);
  return {
    status: d.status === undefined ? '' : d.status === null ? BLANK : d.status,
    reason: text(d.reason),
    problem,
    decided,
  };
}

function ruleAReason(row) {
  if (row.suggested_status === 'Not actionable') return 'Positive risk · ≤90d RSL';
  if (row.suggested_status === 'Actionable') return 'Positive risk · >90d RSL';
  return 'Insufficient evidence';
}

function ruleAMarkup(row) {
  if (CONFLICT_STATUSES.includes(row.suggested_status)) {
    return `<span class="pr-suggest-chip">${esc(row.suggested_status)}</span><small>${esc(ruleAReason(row))}</small>`;
  }
  return '<span class="pr-status is-blank">Unclassified</span><small>Insufficient evidence</small>';
}

function conflictExposureUnit(rows, ce, cov, unit) {
  const field = unit === 'BDT' ? 'exposure_bdt' : 'exposure_kl';
  const key = unit.toLowerCase();
  const hasCe = ce && (ce[key + '_known_rows'] != null || ce[key + '_missing_rows'] != null || Object.prototype.hasOwnProperty.call(ce, key));
  if (hasCe) {
    const known = Number(ce[key + '_known_rows'] ?? 0);
    const missing = Number(ce[key + '_missing_rows'] ?? 0);
    const amount = known > 0 ? amountText(ce[key], unit) : null;
    if (amount == null) return `Unavailable ${unit}`;
    return `${amount} ${unit}${missing ? ` (${count(missing)} unavailable)` : ''}`;
  }
  const covUnit = cov?.units?.[key];
  if (!covUnit) return null;
  let known = 0, missing = 0;
  for (const entry of rows) {
    if (strictNumber(entry.row[field]) != null) known++;
    else missing++;
  }
  if (rows.length && known === 0) return `Unavailable ${unit}`;
  const amount = amountText(covUnit.conflict_known_total, unit);
  if (amount == null) return `Unavailable ${unit}`;
  return `${amount} ${unit}${missing ? ` (${count(missing)} unavailable)` : ''}`;
}

function conflictChipsMarkup(resolver) {
  const total = resolver.rows.length, decided = resolver.decidedCount();
  const ce = resolver.data.conflict_exposure, cov = resolver.data.coverage || {};
  const bdtPart = conflictExposureUnit(resolver.rows, ce, cov, 'BDT');
  const klPart = conflictExposureUnit(resolver.rows, ce, cov, 'KL');
  const expParts = [bdtPart, klPart].filter(Boolean);
  const contextChip = resolver.data.plan_filename
    ? [`Workbook: ${resolver.data.plan_filename}`, '']
    : resolver.data.plan_state === 'provisional' ? ['Pre-action plan (provisional)', ''] : null;
  return [
    [plural(total, 'conflict'), 'is-bad'],
    expParts.length ? [`Conflict exposure: ${expParts.join(' · ')}`, ''] : null,
    contextChip,
    [`${count(decided)} decided`, decided === total && total ? 'is-next' : ''],
    [`${count(total - decided)} remaining`, ''],
  ].filter(Boolean).map(([label, cls]) => `<span class="pr-chip ${cls}">${esc(label)}</span>`).join('');
}

function conflictRowMarkup(resolver, entry) {
  const {index, key, row} = entry;
  const state = conflictRowState(resolver, index), label = esc(key);
  const meta = [row.town, row.material_desc, rslText(row.rsl_days, row.rsl_group)].filter(Boolean).join(' · ');
  const options = [['', 'Choose status…'], ...CONFLICT_STATUSES.map(s => [s, s]), [BLANK, 'Unclassified (blank)']]
    .map(([value, caption]) => `<option value="${esc(value)}"${state.status === value ? ' selected' : ''}>${esc(caption)}</option>`).join('');
  const quickSuggest = CONFLICT_STATUSES.includes(row.suggested_status)
    ? `<button type="button" class="btn sm ghost pr-suggest-btn" data-use-suggested="${index}">Use ${esc(row.suggested_status)}</button>` : '';
  const sourceNote = row.source ? `<small class="pr-src-line">Source: ${esc(sourceText(row.source))}</small>` : '';
  const clearsPlan = typeof row.action_plan_placeholder === 'boolean'
    ? row.action_plan_placeholder
    : isGoodPlanPlaceholder(row.action_plan);
  const planNote = row.action_plan
    ? `<small class="pr-plan${clearsPlan ? ' is-placeholder' : ''}" title="${esc(row.action_plan)}">Plan: ${esc(clip(row.action_plan, 64))}${clearsPlan ? ' <em>(clears on resolve)</em>' : ''}</small>` : '';
  const lmNote = lmReferenceMarkup(row.lm_mitigation_status ?? null, row.lm_action_plan ?? null, {always: true, fallback: row.lm_fallback === true});
  const missingInputs = Array.isArray(row.missing_inputs) && row.missing_inputs.length
    ? `<small class="pr-missing-inputs">Missing: ${esc(row.missing_inputs.join(', '))}</small>` : '';
  const invalidInputs = Array.isArray(row.invalid_inputs) && row.invalid_inputs.length
    ? `<small class="pr-missing-inputs">Invalid: ${esc(row.invalid_inputs.join(', '))}</small>` : '';
  return `<tr data-i="${index}" class="is-conflict"><th scope="row"><span class="pr-batch">${label}</span>${meta ? `<small>${esc(meta)}</small>` : ''}</th>`
    + `<td>${statusMarkup(row.current_status ?? GOOD)}${sourceNote}${planNote}${lmNote}</td>`
    + `<td class="pr-amounts">${riskAmountsMarkup(row)}${missingInputs}${invalidInputs}</td>`
    + `<td>${ruleAMarkup(row)}</td>`
    + `<td><span class="pr-issue is-conflict">${esc(row.issue || 'Classification conflict')}</span></td>`
    + `<td class="pr-decision"><div class="pr-choice${state.problem ? ' is-problem' : ''}${state.decided ? ' is-decided' : ''}" data-i="${index}">`
    + `<div class="pr-resolve-row"><select data-cr-role="status" data-i="${index}" aria-label="New status for batch ${label}">${options}</select>${quickSuggest}</div>`
    + `<input type="text" class="pr-reason" data-cr-role="reason" data-i="${index}" maxlength="${REASON_LIMIT}" value="${esc(state.reason)}" placeholder="Reason (required)" aria-label="Resolution reason for batch ${label}">`
    + `<small class="pr-row-note${state.problem ? ' is-problem' : ''}" id="cr-note-${index}" aria-live="polite">${esc(state.problem || '')}</small></div></td></tr>`;
}

function conflictRowsMarkup(resolver, view = resolver.view()) {
  if (!view.items.length) return `<tr class="pr-empty"><td colspan="6">${resolver.query || resolver.issueFilter ? 'No conflict rows match this filter.' : 'No rows in this view.'}</td></tr>`;
  return view.items.map(entry => conflictRowMarkup(resolver, entry)).join('');
}

function conflictPendingText(resolver) {
  if (resolver.expired) return 'This run changed while you were reviewing. Refresh conflicts to continue.';
  const total = resolver.rows.length, decided = resolver.decidedCount(), incomplete = resolver.incompleteCount();
  if (incomplete) return `${plural(incomplete, 'row')} ${incomplete === 1 ? 'needs' : 'need'} both a status and a reason before applying.`;
  if (!decided) return `0 of ${count(total)} conflicts decided. Resolve all ${count(total)} to unblock settlement.`;
  const remaining = total - decided;
  if (remaining) return `${count(decided)} of ${count(total)} conflicts decided (${count(remaining)} will remain blocked until resolved).`;
  return `All ${count(total)} conflicts decided. Click Apply resolutions below to save without replacing sales’ workbook.`;
}

function conflictBulkButtonLabel(resolver, bulkStatus) {
  const targets = resolver.undecidedMatching();
  if (!targets.length) return 'No undecided matching conflicts';
  const scope = bulkScopeText(targets, resolver.view(), resolver.isFiltered(), 'conflict');
  if (bulkStatus === BLANK) return `Clear ${scope} to Unclassified`;
  if (CONFLICT_STATUSES.includes(bulkStatus)) return `Set ${scope} to ${bulkStatus}`;
  return `Apply status to ${scope}`;
}

function conflictSuggestedButtonLabel(resolver) {
  const targets = resolver.undecidedSuggested();
  if (!targets.length) return 'No undecided Rule A suggestions';
  const scope = bulkScopeText(targets, resolver.view(), resolver.isFiltered(), 'conflict');
  return `Apply Rule A to ${scope}`;
}

/** Complete in-app conflict resolver modal body. */
function conflictMarkup(resolver) {
  const chips = conflictChipsMarkup(resolver);
  const historyNotice = resolver.data.history_warning
    ? `<p class="plan-notice is-warn">Prior-month reference unavailable: ${esc(resolver.data.history_warning)}</p>` : '';
  const filters = Object.entries(CONFLICT_FILTERS)
    .map(([v, l]) => `<option value="${v}"${resolver.filter === v ? ' selected' : ''}>${l}</option>`).join('');
  const issues = [['', 'All issues'], ...resolver.issues().map(i => [i, i])]
    .map(([v, l]) => `<option value="${esc(v)}"${resolver.issueFilter === v ? ' selected' : ''}>${esc(l)}</option>`).join('');
  const bulkOptions = [['', 'Choose bulk status…'], ...CONFLICT_STATUSES.map(s => [s, s]), [BLANK, 'Unclassified (blank)']]
    .map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join('');
  const view = resolver.view();
  return `<div class="plan-review conflict-resolver"><div class="plan-review-summary" id="crChips">${chips}</div>`
    + '<p class="pr-lede">Resolve Good stock classification conflicts directly in the app. Untouched rows, real action plan remarks and frozen exposure amounts stay unchanged; Good-stock placeholder remarks are cleared on resolution, and every decision is recorded in the audit trail.</p>'
    + historyNotice
    + `<div class="plan-review-tools"><label class="pr-search"><span>Search</span><input type="search" id="crSearch" value="${esc(resolver.query)}" placeholder="Batch, town, SKU, source, remark or issue"></label>`
    + `<label class="pr-filter"><span>Show</span><select id="crFilter">${filters}</select></label>`
    + `<label class="pr-filter"><span>Issue</span><select id="crIssue">${issues}</select></label></div>`
    + `<div class="pr-bulk-bar"><label><span>Bulk status</span><select id="crBulkStatus">${bulkOptions}</select></label>`
    + `<label class="pr-bulk-reason"><span>Shared reason (required for bulk)</span><input type="text" id="crBulkReason" maxlength="${REASON_LIMIT}" placeholder="e.g. Positive frozen exposure verified"></label>`
    + (resolver.hasAnySuggested()
      ? `<button type="button" class="btn sm soft" id="crApplySuggested" disabled>${esc(conflictSuggestedButtonLabel(resolver))}</button>` : '')
    + `<button type="button" class="btn sm" id="crApplyBulk" disabled>${esc(conflictBulkButtonLabel(resolver, ''))}</button>`
    + `<button type="button" class="btn sm ghost" id="crUndoBulk"${resolver.lastBulk.length ? '' : ' hidden'}>Undo</button></div>`
    + `<p class="pr-pending${resolver.remainingCount() ? ' is-pending' : ''}" id="crPending" role="status" aria-live="polite">${esc(conflictPendingText(resolver))}</p>`
    + '<div class="plan-review-scroll"><table class="plan-review-table conflict-table"><caption class="sr-only">Good stock classification conflicts</caption><thead><tr>'
    + '<th scope="col">Batch</th><th scope="col">Current &amp; source</th><th scope="col">Frozen risk</th><th scope="col">Calculated (Rule A)</th><th scope="col">Conflict issue</th><th scope="col">Resolution</th>'
    + `</tr></thead><tbody id="crRows">${conflictRowsMarkup(resolver, view)}</tbody></table></div>`
    + `<nav class="plan-review-pager" id="crPager" aria-label="Conflict pages">${pagerMarkup(view)}</nav></div>`;
}

const activeMounts = new WeakMap();
function attachMount(container, host, listeners) {
  const prev = activeMounts.get(container);
  if (prev) prev();
  for (const [type, fn] of listeners) host.addEventListener(type, fn);
  const dispose = () => {
    for (const [type, fn] of listeners) host.removeEventListener?.(type, fn);
    if (activeMounts.get(container) === dispose) activeMounts.delete(container);
  };
  activeMounts.set(container, dispose);
  return dispose;
}

function mountConflictResolver(container, resolver, {onChange = () => {}, announce = () => {}} = {}) {
  container.html = conflictMarkup(resolver);
  const host = container.querySelector('.plan-review') || container;
  const q = selector => host.querySelector(selector);
  function summary() {
    const pending = q('#crPending');
    pending.textContent = conflictPendingText(resolver);
    pending.classList.toggle('is-pending', resolver.remainingCount() > 0 || resolver.incompleteCount() > 0);
    const bulkStatus = q('#crBulkStatus').value;
    const bulkReason = text(q('#crBulkReason').value).trim();
    const applyBulk = q('#crApplyBulk');
    applyBulk.textContent = conflictBulkButtonLabel(resolver, bulkStatus);
    applyBulk.disabled = resolver.expired || !bulkStatus || !bulkReason || !resolver.undecidedMatching().length;
    const applySuggested = q('#crApplySuggested');
    if (applySuggested) {
      applySuggested.textContent = conflictSuggestedButtonLabel(resolver);
      applySuggested.disabled = resolver.expired || !bulkReason || !resolver.undecidedSuggested().length;
    }
    q('#crUndoBulk').hidden = !resolver.lastBulk.length;
    const chips = q('#crChips');
    if (chips) chips.html = conflictChipsMarkup(resolver);
    onChange();
  }
  function syncRow(index) {
    const cell = host.querySelector(`.pr-choice[data-i="${index}"]`);
    if (!cell) return;
    const state = conflictRowState(resolver, index);
    const select = cell.querySelector('[data-cr-role="status"]');
    const reason = cell.querySelector('[data-cr-role="reason"]');
    if (select.value !== state.status) select.value = state.status;
    if (reason.value !== state.reason) reason.value = state.reason;
    const note = cell.querySelector('.pr-row-note');
    note.textContent = state.problem || '';
    note.classList.toggle('is-problem', !!state.problem);
    cell.classList.toggle('is-problem', !!state.problem);
    cell.classList.toggle('is-decided', state.decided);
  }
  function draw() {
    const view = resolver.view();
    q('#crRows').html = conflictRowsMarkup(resolver, view);
    q('#crPager').html = pagerMarkup(view);
    q('#crFilter').value = resolver.filter;
    q('#crIssue').value = resolver.issueFilter;
    if (q('#crSearch').value !== resolver.query) q('#crSearch').value = resolver.query;
    summary();
  }
  const index = el => Number(el.dataset.i);
  const onChangeEvent = event => {
    const el = event.target;
    if (el.matches('select[data-cr-role="status"]')) {
      resolver.setStatus(index(el), el.value === '' ? undefined : el.value === BLANK ? null : el.value);
      syncRow(index(el));
    } else if (el.id === 'crFilter') {
      resolver.setFilter(el.value);
      draw();
      return;
    } else if (el.id === 'crIssue') {
      resolver.setIssueFilter(el.value);
      draw();
      return;
    } else if (el.id === 'crBulkStatus') {
      summary();
      return;
    } else return;
    summary();
  };
  const onInputEvent = event => {
    const el = event.target;
    if (el.matches('input[data-cr-role="reason"]')) {
      resolver.setReason(index(el), el.value);
      syncRow(index(el));
      summary();
    } else if (el.id === 'crSearch') {
      resolver.setQuery(el.value);
      draw();
    } else if (el.id === 'crBulkReason') {
      summary();
    }
  };
  const onClickEvent = event => {
    const pageButton = event.target.closest('[data-page]');
    if (pageButton && !pageButton.disabled) {
      const direction = pageButton.dataset.dir;
      resolver.setPage(pageButton.dataset.page);
      draw();
      q('.plan-review-scroll').scrollTop = 0;
      (q(`#crPager [data-dir="${direction}"]:not([disabled])`) || q('#crPager [data-dir]:not([disabled])'))?.focus();
      return;
    }
    const useSuggested = event.target.closest('[data-use-suggested]');
    if (useSuggested) {
      const i = Number(useSuggested.dataset.useSuggested);
      const suggested = resolver.entry(i).row.suggested_status;
      if (CONFLICT_STATUSES.includes(suggested)) {
        resolver.setStatus(i, suggested);
        const bulkReason = text(q('#crBulkReason').value).trim();
        if (!text(resolver.decision(i)?.reason).trim() && bulkReason) resolver.setReason(i, bulkReason);
        syncRow(i);
        summary();
        host.querySelector(`.pr-choice[data-i="${i}"] [data-cr-role="reason"]`)?.focus();
      }
      return;
    }
    if (event.target.closest('#crApplySuggested')) {
      const n = resolver.applySuggested(q('#crBulkReason').value);
      draw();
      announce(`Applied calculated suggestions to ${plural(n, 'conflict')}.`);
    } else if (event.target.closest('#crApplyBulk')) {
      const raw = q('#crBulkStatus').value;
      const status = raw === BLANK ? null : raw;
      const {applied, cleared} = resolver.applyBulkStatus(status, q('#crBulkReason').value);
      draw();
      announce(cleared ? `Cleared ${plural(cleared, 'conflict')} to Unclassified.` : `Set ${plural(applied, 'conflict')} to ${status}.`);
    } else if (event.target.closest('#crUndoBulk')) {
      const n = resolver.undoBulk();
      draw();
      announce(`Undid bulk resolution on ${plural(n, 'conflict')}.`);
    }
  };
  const dispose = attachMount(container, host, [['change', onChangeEvent], ['input', onInputEvent], ['click', onClickEvent]]);
  summary();
  return {draw, summary, dispose};
}

/* ---- Settlement summary ---- */

function unitCoverage(units, unit, label) {
  const u = units?.[unit];
  if (!u) return '';
  return `<dt>${label} known</dt><dd>${count(u.known_rows)} batches${u.missing_rows ? ` <span class="pr-missing">· ${count(u.missing_rows)} unavailable</span>` : ''}</dd>`;
}

function subsetExposureUnit(subset, covUnit, subsetTotalKey, knownKey, missingKey, unit) {
  const key = unit.toLowerCase();
  const hasSubset = subset && (
    subset[key + '_known_rows'] != null
    || subset[key + '_missing_rows'] != null
    || Object.prototype.hasOwnProperty.call(subset, key)
  );
  if (hasSubset) {
    const known = Number(subset[key + '_known_rows'] ?? 0);
    const missing = Number(subset[key + '_missing_rows'] ?? 0);
    const amount = known > 0 ? amountText(subset[key], unit) : null;
    if (amount == null) return `Unavailable ${unit}`;
    return `${amount} ${unit}${missing ? ` (${count(missing)} unavailable)` : ''}`;
  }
  if (!covUnit) return null;
  if (covUnit[knownKey] != null || covUnit[missingKey] != null) {
    const known = Number(covUnit[knownKey] ?? 0);
    const missing = Number(covUnit[missingKey] ?? 0);
    const amount = known > 0 ? amountText(covUnit[subsetTotalKey], unit) : null;
    if (amount == null) return `Unavailable ${unit}`;
    return `${amount} ${unit}${missing ? ` (${count(missing)} unavailable)` : ''}`;
  }
  if (Number(covUnit.known_rows ?? 0) === 0 && Number(covUnit.missing_rows ?? 0) > 0) {
    return `Unavailable ${unit}`;
  }
  const amount = amountText(covUnit[subsetTotalKey], unit);
  return amount == null ? null : `${amount} ${unit}`;
}

function unclassifiedExposureMarkup(units, unclassified, unclassifiedExposure = null) {
  if (!unclassified || (!units && !unclassifiedExposure)) return '';
  const bdt = subsetExposureUnit(
    unclassifiedExposure, units?.bdt, 'unclassified_known_total',
    'unclassified_known_rows', 'unclassified_missing_rows', 'BDT',
  );
  const kl = subsetExposureUnit(
    unclassifiedExposure, units?.kl, 'unclassified_known_total',
    'unclassified_known_rows', 'unclassified_missing_rows', 'KL',
  );
  const parts = [bdt, kl].filter(Boolean);
  if (!parts.length) return '';
  return `<dt>Unclassified exposure</dt><dd>${parts.map(esc).join(' · ')}</dd>`;
}

/** Settlement dialog body. Conflicts are a blocker the server also enforces. */
function settlementMarkup(check) {
  const coverage = check.coverage || {}, conflicts = Number(check.conflicts || 0);
  const unknown = Number(coverage.unknown_status_rows || 0);
  const month = /^\d{4}-\d{2}$/.test(check.month || '')
    ? new Date(check.month + '-01T00:00:00Z').toLocaleDateString('en-GB', {month: 'long', year: 'numeric', timeZone: 'UTC'}) : text(check.month);
  const rows = Array.isArray(check.conflict_rows) ? check.conflict_rows : [];
  const blocker = conflicts ? `<div class="plan-blocker" role="alert"><b>Settlement is blocked by ${plural(conflicts, 'Good stock classification conflict')}.</b>`
    + '<p>These batches are labelled Good stock, but their frozen risk facts contradict Good stock. Resolve them directly in the app or upload a revised action plan, then settle.</p>'
    + listPreview(rows, r => `<b>${esc(r.batch_index)}</b>: ${esc(r.classification_issue || 'Classification conflict')}`)
    + '<div class="plan-blocker-actions"><button type="button" class="btn sm soft" data-resolve-conflicts>Resolve conflicts in app</button></div></div>' : '';
  return `${blocker}<p><b>${esc(month)}</b> · ${plural(check.batches, 'batch', 'batches')} · ${count(check.without_status)} Unclassified${unknown ? ` (${count(unknown)} with an unrecognised status)` : ''}.</p>`
    + `<dl class="plan-checks plan-coverage">${unitCoverage(coverage.units, 'bdt', 'Exposure in BDT')}${unitCoverage(coverage.units, 'kl', 'Exposure in KL')}`
    + `${unclassifiedExposureMarkup(coverage.units, check.without_status, check.unclassified_exposure)}`
    + `<dt>Classification conflicts</dt><dd>${count(conflicts)}</dd></dl>`
    + '<p>Unavailable amounts are not counted as zero. Settling publishes the frozen snapshot to history and archives other runs for this month.</p>';
}

/* ---- Browser binding ---- */

/** Bind a review to its rendered body. Decisions update rows in place so focus and typed text stay. */
function mountReview(container, review, {filename = '', onChange = () => {}, announce = () => {}} = {}) {
  container.html = reviewMarkup(review, filename);
  const host = container.querySelector('.plan-review') || container;
  const q = selector => host.querySelector(selector);
  function summary() {
    const pending = q('#prPending');
    pending.textContent = pendingText(review);
    pending.classList.toggle('is-pending', !!review.pendingCount());
    const group = q('#prGroupUse');
    group.textContent = groupLabel(review);
    group.disabled = review.expired || !review.eligible().length;
    const resolve = q('#prGroupResolve');
    if (resolve) {
      resolve.textContent = conflictGroupLabel(review);
      resolve.disabled = review.expired || !review.resolvableConflicts().length;
    }
    q('#prUndoGroup').hidden = !review.lastGroup.length;
    onChange();
  }
  function syncRow(index) {
    const cell = host.querySelector(`fieldset.pr-choice[data-i="${index}"]`);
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
  const onChangeEvent = event => {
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
  };
  const onInputEvent = event => {
    const el = event.target;
    if (el.matches('input[data-role="reason"]')) {
      review.setReason(index(el), el.value);
      syncRow(index(el));
      summary();
    } else if (el.id === 'prSearch') {
      review.setQuery(el.value);
      draw();
    }
  };
  const onClickEvent = event => {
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
    } else if (event.target.closest('#prGroupResolve')) {
      const n = review.useConflictResolutions();
      draw();
      announce(`Use proposed applied to ${plural(n, 'resolved conflict')}. Unresolved conflicts and unrecognised statuses still need individual decisions.`);
    } else if (event.target.closest('#prUndoGroup')) {
      const n = review.undoGroup();
      draw();
      announce(`Removed the grouped choice from ${plural(n, 'row')}.`);
    }
  };
  const dispose = attachMount(container, host, [['change', onChangeEvent], ['input', onInputEvent], ['click', onClickEvent]]);
  return {draw, summary, dispose};
}

const api = {
  GOOD, STATUSES, CONFLICT_STATUSES, GOOD_PLAN_PLACEHOLDERS: Object.freeze([...GOOD_PLAN_PLACEHOLDERS]),
  CHOICES, FILTERS, CONFLICT_FILTERS, BLANK, PAGE_SIZE,
  PlanReview, ConflictResolver,
  rowFacts, decisionProblem, serializeDecision, amountText, rslText, exactAmountTitle, sourceText,
  reviewMarkup, rowsMarkup, rowMarkup, pagerMarkup, settlementMarkup, failureAdvice, errorBatch, mountReview,
  conflictMarkup, conflictRowsMarkup, conflictRowMarkup, mountConflictResolver,
};
root.FSNEPlanReview = api;
if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
