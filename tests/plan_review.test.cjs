const {test} = require('node:test');
const assert = require('node:assert/strict');
const R = require('../ui/plan_review.js');

const GOOD = 'RSL>10M_Good stock';
/** One server review row (server/plan_import.py review_proposal) with domain defaults. */
function row(batch, fields = {}) {
  return {
    batch_index: batch, before_status: 'Actionable', proposed_status: 'Actionable',
    before_plan: 'Push sales', proposed_plan: 'Push sales', source: 'returned', issue: null,
    exposure_bdt: 1200, exposure_kl: 0.5, requires_resolution: false, classification_conflict: false,
    change_kind: 'plan', note_proposed_status: null, note_proposed_plan: null, ...fields,
  };
}
const statusChange = (batch, before, proposed, fields = {}) => row(batch, {before_status: before, proposed_status: proposed,
  requires_resolution: true, change_kind: proposed == null ? 'cleared' : 'classification', ...fields});
/** Accepted Good stock with positive exposure, returned unchanged: an inherited conflict. */
const inheritedConflict = batch => row(batch, {before_status: GOOD, proposed_status: GOOD, requires_resolution: true,
  classification_conflict: true, change_kind: 'conflict', issue: 'Good stock has positive exposure or LND'});
function check(review, extra = {}) {
  return {token: 'a'.repeat(32), batches_matched: review.length, blank_remarks: 0, blank_statuses: 0, unrecognised_statuses: 0,
    unrecognised_values: [], review, conflicts: review.filter(r => r.classification_conflict).length,
    protected_changes: 0, protected_changes_list: [], routine_plan_edits: {count: 0, rows: []}, ...extra};
}
const indexOf = (review, batch) => review.rows.find(r => r.key === batch).index;

test('nothing is decided by default and accept stays unavailable', () => {
  const review = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable'), inheritedConflict('b2'), row('b3')]));
  assert.equal(review.decisions.size, 0);
  assert.equal(review.requiredCount(), 2);
  assert.equal(review.pendingCount(), 2);
  assert.equal(review.ready(), false);
  assert.throws(() => review.payload(), /2 classification decisions still needed/);
  const html = R.reviewMarkup(review);
  assert.doesNotMatch(html, /\bchecked\b/);
  // Only the filter and the empty "Choose status…" placeholder are preselected.
  assert.deepEqual([...html.matchAll(/<option value="([^"]*)"[^>]*selected/g)].map(m => m[1]), ['pending', '', '']);
  assert.match(html, /2 classification decisions still needed, of 2/);
});

test('status changes and clears need an explicit choice and serialize exactly', () => {
  const review = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable'), statusChange('b2', 'Not actionable', null)]));
  review.choose(indexOf(review, 'b1'), 'use');
  assert.equal(review.ready(), false);
  review.choose(indexOf(review, 'b2'), 'use');
  assert.equal(review.ready(), true);
  assert.deepEqual(review.payload(), {token: 'a'.repeat(32), decisions: {b1: {choice: 'use'}, b2: {choice: 'use'}}});
  const cleared = R.rowMarkup(review, review.rows[1]);
  assert.match(cleared, /Status cleared/);
  assert.match(cleared, /pr-status is-blank">Unclassified/);
});

test('grouped use covers only undecided, unconflicted, valid rows and can be undone', () => {
  const rows = [
    statusChange('plain', 'Actionable', 'Not actionable'),
    statusChange('cleared', 'Incorrect Stock', null),
    statusChange('decided', 'Actionable', 'Incorrect Stock'),
    inheritedConflict('conflict'),
    statusChange('resolving-conflict', GOOD, 'Actionable', {classification_conflict: true, issue: 'Good stock has positive exposure or LND'}),
    statusChange('unknown', 'Actionable', 'Maybe later', {issue: 'Unknown classification'}),
    statusChange('bad-good', 'Actionable', GOOD, {classification_conflict: true, issue: 'Good stock has missing exposure amounts', exposure_bdt: null}),
    row('plan-only', {proposed_plan: 'Transfer to Sylhet'}),
  ];
  const review = new R.PlanReview(check(rows));
  review.choose(indexOf(review, 'decided'), 'keep');
  assert.deepEqual(review.eligible().map(r => r.key), ['plain', 'cleared']);
  assert.deepEqual(review.resolvableConflicts().map(r => r.key), ['resolving-conflict']);
  assert.match(R.reviewMarkup(review), /Use proposed for 2 eligible rows/);
  assert.match(R.reviewMarkup(review), /id="prGroupResolve"[^>]*>Use proposed for 1 resolved conflict</);
  assert.equal(review.useEligible(), 2);
  assert.equal(review.decision(indexOf(review, 'decided')).choice, 'keep');
  for (const key of ['conflict', 'resolving-conflict', 'unknown', 'bad-good']) assert.equal(review.decision(indexOf(review, key)), undefined, key);
  assert.equal(review.pendingCount(), 4);
  assert.equal(review.ready(), false);
  assert.equal(review.undoGroup(), 2);
  assert.equal(review.decision(indexOf(review, 'plain')), undefined);
  assert.equal(review.decision(indexOf(review, 'decided')).choice, 'keep');
});

test('grouped conflict resolution approves only valid conflict resolutions and can be undone', () => {
  const rows = [
    statusChange('plain', 'Actionable', 'Not actionable'),
    inheritedConflict('still-good'),
    statusChange('resolved-actionable', GOOD, 'Actionable', {classification_conflict: true, issue: 'Good stock has positive exposure or LND'}),
    statusChange('resolved-cleared', GOOD, null, {classification_conflict: true, issue: 'Good stock has missing exposure amounts', exposure_bdt: null}),
    statusChange('conflict-unknown', GOOD, 'Pending TM', {classification_conflict: true, issue: 'Unknown classification'}),
    statusChange('bad-good', 'Actionable', GOOD, {classification_conflict: true, issue: 'Good stock has positive exposure or LND'}),
  ];
  const review = new R.PlanReview(check(rows));
  assert.equal(review.hasResolvableConflicts(), true);
  assert.deepEqual(review.resolvableConflicts().map(r => r.key), ['resolved-actionable', 'resolved-cleared']);
  assert.match(R.reviewMarkup(review), /Use proposed for 2 resolved conflicts/);
  assert.equal(review.useEligible(), 1);
  assert.equal(review.useConflictResolutions(), 2);
  assert.equal(review.decision(indexOf(review, 'plain')).choice, 'use');
  assert.equal(review.decision(indexOf(review, 'resolved-actionable')).choice, 'use');
  assert.equal(review.decision(indexOf(review, 'resolved-cleared')).choice, 'use');
  for (const key of ['still-good', 'conflict-unknown', 'bad-good']) assert.equal(review.decision(indexOf(review, key)), undefined, key);
  assert.equal(review.pendingCount(), 3);
  assert.equal(review.undoGroup(), 2);
  assert.equal(review.decision(indexOf(review, 'resolved-actionable')), undefined);
  assert.equal(review.decision(indexOf(review, 'resolved-cleared')), undefined);
  // Undo reverted only the last grouped action; the earlier routine approval stayed.
  assert.equal(review.decision(indexOf(review, 'plain')).choice, 'use');
  // Without any resolvable conflicts, the conflict bulk button is omitted.
  const noResolvable = new R.PlanReview(check([statusChange('p', 'Actionable', 'Not actionable'), inheritedConflict('c')]));
  assert.equal(noResolvable.hasResolvableConflicts(), false);
  assert.doesNotMatch(R.reviewMarkup(noResolvable), /id="prGroupResolve"/);
});

test('a contradicted Good stock proposal cannot be used or set', () => {
  const rows = [
    statusChange('positive', 'Actionable', GOOD, {classification_conflict: true, issue: 'Good stock has positive exposure or LND', exposure_bdt: 1e-9, exposure_kl: 0}),
    statusChange('valid-good', 'Actionable', GOOD, {exposure_bdt: 0, exposure_kl: 0}),
    statusChange('risky-other', 'Actionable', 'Not actionable', {exposure_bdt: 0, exposure_kl: null}),
  ];
  const review = new R.PlanReview(check(rows));
  const positive = indexOf(review, 'positive');
  assert.throws(() => review.choose(positive, 'use'), /not valid for this batch: Good stock has positive exposure or LND/);
  assert.equal(review.decision(positive), undefined);
  assert.match(R.rowMarkup(review, review.entry(positive)), /value="use" data-choice data-i="0" disabled/);
  review.setStatus(positive, GOOD);
  review.setReason(positive, 'Sales says it is fine');
  assert.equal(review.problem(positive), 'Good stock is not valid for this batch.');
  assert.match(R.rowMarkup(review, review.entry(positive)), /<option value="RSL&#62;10M_Good stock" selected disabled>/);
  const valid = indexOf(review, 'valid-good');
  review.choose(valid, 'use');
  assert.equal(review.problem(valid), null);
  // Unavailable KL means Good cannot be asserted even when no server conflict exists yet.
  const risky = indexOf(review, 'risky-other');
  review.setStatus(risky, GOOD);
  review.setReason(risky, 'Reviewed');
  assert.equal(review.problem(risky), 'Good stock is not valid for this batch.');
});

test('keeping an inherited conflict needs a nonblank reason and says settlement stays blocked', () => {
  const review = new R.PlanReview(check([inheritedConflict('b1')]));
  assert.equal(review.entry(0).facts.useProblem.startsWith('Good stock is not valid'), true);
  review.choose(0, 'keep');
  assert.equal(review.problem(0), 'Give a reason for keeping this conflict.');
  review.setReason(0, '   ');
  assert.equal(review.ready(), false);
  review.setReason(0, '  Investigating with sales  ');
  assert.equal(review.ready(), true);
  assert.deepEqual(review.payload().decisions, {b1: {choice: 'keep', reason: 'Investigating with sales'}});
  const html = R.rowMarkup(review, review.entry(0));
  assert.match(html, /Settlement remains blocked until it is resolved/);
  assert.doesNotMatch(html, /data-role="reason"[^>]*hidden/);
  // Keeping an ordinary row needs no reason.
  const plain = new R.PlanReview(check([statusChange('b2', 'Actionable', 'Not actionable')]));
  plain.choose(0, 'keep');
  assert.deepEqual(plain.payload().decisions, {b2: {choice: 'keep'}});
});

test('setting a canonical status needs a chosen status and a reason; Unclassified is explicit', () => {
  const review = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable')]));
  review.choose(0, 'set');
  assert.equal(review.problem(0), 'Choose the status to set.');
  review.setStatus(0, 'Incorrect Stock');
  assert.equal(review.problem(0), 'Give a reason for setting this status.');
  assert.throws(() => review.setStatus(0, 'Good'), /recognised status/);
  review.setReason(0, 'Batch is mislabelled');
  assert.deepEqual(review.payload().decisions.b1, {choice: 'set', status: 'Incorrect Stock', reason: 'Batch is mislabelled'});
  review.setStatus(0, null);
  assert.deepEqual(review.payload().decisions.b1, {choice: 'set', status: null, reason: 'Batch is mislabelled'});
  // Switching choices keeps typed text but serializes only the chosen decision.
  review.choose(0, 'use');
  assert.deepEqual(review.payload().decisions.b1, {choice: 'use'});
  review.choose(0, 'set');
  assert.equal(review.decision(0).reason, 'Batch is mislabelled');
  assert.throws(() => review.choose(0, 'approve'), /Invalid review choice/);
});

test('pagination, filters and search never lose decisions', () => {
  const rows = Array.from({length: 120}, (_, i) => statusChange('batch-' + String(i).padStart(3, '0'), 'Actionable', 'Not actionable'));
  rows.push(row('plan-only', {proposed_plan: 'Return to depot'}));
  const review = new R.PlanReview(check(rows));
  let view = review.view();
  assert.equal(view.items.length, 50);
  assert.equal(view.pages, 3);
  const kept = view.items[3].index;
  review.choose(kept, 'keep');
  review.setPage(2);
  view = review.view();
  assert.equal(view.items.length, 19);
  const used = view.items[0].index;
  review.choose(used, 'use');
  review.setPage(0);
  // The pending filter is recomputed on navigation: decided rows leave it, but stay decided.
  assert.equal(review.view().total, 118);
  review.setFilter('required');
  assert.equal(review.view().total, 120);
  assert.equal(review.decision(kept).choice, 'keep');
  assert.equal(review.decision(used).choice, 'use');
  review.setFilter('plans');
  assert.deepEqual(review.view().items.map(r => r.key), ['plan-only']);
  review.setFilter('all');
  review.setPage(9);
  assert.equal(review.view().page, 2);
  review.setQuery('BATCH-11');
  assert.equal(review.view().page, 0);
  assert.equal(review.view().total, 10);
  assert.equal(review.pendingCount(), 118);
  assert.match(R.pagerMarkup(review.view()), /1–10 of 10 · page 1 of 1/);
  assert.equal(review.reveal('batch-007'), true);
  assert.deepEqual(review.view().items.map(r => r.key), ['batch-007']);
  assert.equal(review.reveal('missing'), false);
});

test('all server text is escaped in review and settlement markup', () => {
  const hostile = '<img src=x onerror="alert(1)">';
  const review = new R.PlanReview(check([
    statusChange(hostile, hostile, 'Actionable', {issue: hostile, before_plan: hostile, source: hostile}),
  ], {unrecognised_values: [hostile], protected_changes: 1,
    protected_changes_list: [{batch_index: hostile, column: hostile, before: hostile, returned: 1}],
    routine_plan_edits: {count: 1, rows: [{batch_index: hostile, before_plan: hostile, proposed_plan: null}]}}));
  const html = R.reviewMarkup(review, hostile);
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&#60;img src=x onerror=&#34;alert\(1\)&#34;&#62;/);
  const settle = R.settlementMarkup({month: '2026-08', batches: 2, without_status: 0, conflicts: 1,
    conflict_rows: [{batch_index: hostile, mitigation_status: GOOD, classification_issue: hostile}], coverage: {}});
  assert.doesNotMatch(settle, /<img/);
});

test('missing amounts are unavailable, never zero, and the other unit stays visible', () => {
  const review = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable', {exposure_bdt: null, exposure_kl: 2.25})]));
  const html = R.rowMarkup(review, review.entry(0));
  assert.match(html, /pr-amount is-missing">Unavailable <small>BDT/);
  assert.match(html, /pr-amount">2.25 <small>KL/);
  assert.equal(R.amountText(null, 'BDT'), null);
  assert.equal(R.amountText(Number.NaN, 'KL'), null);
  assert.equal(R.amountText(0, 'BDT'), '0');
  assert.equal(R.amountText(1e-12, 'BDT'), '< 1');
  assert.equal(R.amountText(0.0004, 'KL'), '< 0.001');
  assert.equal(R.amountText(-0.0004, 'KL'), '> −0.001');
  assert.equal(R.amountText(1234567.4, 'BDT'), '1,234,567');
  assert.equal(R.amountText(-1500, 'BDT'), '−1,500');
});

test('unrecognised statuses must be resolved; an unrecognised accepted status keeps as Unclassified', () => {
  const review = new R.PlanReview(check([
    statusChange('returned-unknown', 'Actionable', 'Pending TM', {issue: 'Unknown classification'}),
    statusChange('legacy-unknown', 'Legacy mystery', 'Legacy mystery', {change_kind: 'plan', issue: 'Unknown classification'}),
  ], {unrecognised_statuses: 2, unrecognised_values: ['Legacy mystery', 'Pending TM']}));
  const returned = review.entry(0), legacy = review.entry(1);
  assert.match(returned.facts.useProblem, /“Pending TM” is not a recognised status/);
  assert.throws(() => review.choose(0, 'use'));
  const html = R.reviewMarkup(review);
  assert.match(html, /pr-status is-unknown">Pending TM<small>Unrecognised/);
  assert.match(html, /Unrecognised statuses in the file: Legacy mystery, Pending TM/);
  assert.equal(legacy.facts.keepLabel, 'Keep as Unclassified');
  review.choose(1, 'keep');
  review.choose(0, 'keep');
  assert.equal(review.ready(), true);
  assert.match(R.rowMarkup(review, legacy), /unrecognised accepted status becomes Unclassified/);
});

test('draft-note and plan-only rows are shown with provenance but need no decision', () => {
  const review = new R.PlanReview(check([
    row('note', {source: 'previous_exact+notes', issue: 'Draft note differs from baseline', note_proposed_status: 'Not actionable'}),
    row('plan', {proposed_plan: 'Liquidate'}),
  ], {routine_plan_edits: {count: 1, rows: [{batch_index: 'plan', before_plan: 'Push sales', proposed_plan: 'Liquidate'}]}}));
  assert.equal(review.requiredCount(), 0);
  assert.equal(review.ready(), true);
  assert.deepEqual(review.payload().decisions, {});
  assert.equal(review.filter, 'all');
  const html = R.reviewMarkup(review);
  assert.match(html, /Carried from last month \+ Draft note/);
  assert.match(html, /Draft note suggested status: Not actionable/);
  assert.match(html, /Draft note shown for reference; not applied/);
  assert.match(html, /1 action plan remark will be updated. These are routine and need no decision/);
  assert.match(html, /No classification decisions are needed/);
  assert.throws(() => review.choose(0, 'keep'), /Invalid review choice/);
});

test('protected numeric edits are listed as ignored', () => {
  const list = Array.from({length: 25}, (_, i) => ({batch_index: 'b' + i, column: 'exposure_bdt', before: 10, returned: 0}));
  const html = R.reviewMarkup(new R.PlanReview(check([row('b0')], {protected_changes: 25, protected_changes_list: list})));
  assert.match(html, /25 protected cells edited in the workbook will be ignored/);
  assert.match(html, /b0 · exposure_bdt: 10 → 0/);
  assert.match(html, /and 5 more/);
});

test('an expired check blocks submission; decisions never carry to a new token', () => {
  const first = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable')]));
  first.choose(0, 'use');
  first.expire();
  assert.equal(first.ready(), false);
  assert.throws(() => first.payload(), /expired/);
  const second = new R.PlanReview({...check([statusChange('b1', 'Actionable', 'Not actionable')]), token: 'b'.repeat(32)});
  assert.equal(second.decisions.size, 0);
  assert.equal(second.ready(), false);
});

test('malformed check responses fail loudly', () => {
  assert.throws(() => new R.PlanReview({token: 'x'}), /no review details/);
  assert.throws(() => new R.PlanReview(check([row('b1'), row('b1')])), /repeats or omits a batch/);
});

test('server failures map to a fresh download or a new check, never a forced accept', () => {
  for (const message of ['Stale action plan; download a fresh workbook and check it again', 'Untagged action plan; download a fresh workbook from this run',
    'Action plan belongs to a different run', 'Action plan identity was changed', 'Could not validate this tagged action plan. Download a fresh workbook.']) {
    assert.equal(R.failureAdvice(message).kind, 'export', message);
  }
  for (const message of ['The plan check has expired. Check the file again', 'Run changed during upload; check the file again']) {
    assert.equal(R.failureAdvice(message).kind, 'recheck', message);
  }
  assert.equal(R.failureAdvice('Immutable identity changed: b1 / Batch').kind, null);
  const review = new R.PlanReview(check([statusChange('item-0-0-0', 'Actionable', GOOD)]));
  assert.equal(R.errorBatch('Good stock conflicts with frozen risk facts; choose another classification: item-0-0-0', review), 'item-0-0-0');
  assert.equal(R.errorBatch('Explicit classification decision required: other', review), null);
});

test('settlement shows the conflict blocker, unclassified exposure and in-app resolve button', () => {
  const coverage = {rows: 10, conflict_rows: 2, unclassified_rows: 3, unknown_status_rows: 1,
    units: {bdt: {known_rows: 9, missing_rows: 1, known_total: 5, unclassified_known_total: 2500},
      kl: {known_rows: 10, missing_rows: 0, known_total: 1, unclassified_known_total: 0.125}}};
  const html = R.settlementMarkup({month: '2026-08', batches: 10, without_status: 3, conflicts: 2, coverage,
    conflict_rows: [{batch_index: 'b1', classification_issue: 'Good stock has positive exposure or LND'}, {batch_index: 'b2', classification_issue: null}]});
  assert.match(html, /role="alert"><b>Settlement is blocked by 2 Good stock classification conflicts/);
  assert.match(html, /data-resolve-conflicts>Resolve conflicts in app</);
  assert.match(html, /August 2026<\/b> · 10 batches · 3 Unclassified \(1 with an unrecognised status\)/);
  assert.match(html, /Exposure in BDT known<\/dt><dd>9 batches <span class="pr-missing">· 1 unavailable/);
  assert.match(html, /Exposure in KL known<\/dt><dd>10 batches<\/dd>/);
  assert.match(html, /Unclassified exposure<\/dt><dd>2,500 BDT · 0.125 KL<\/dd>/);
  assert.match(html, /<b>b1<\/b>: Good stock has positive exposure or LND/);
  const clear = R.settlementMarkup({month: '2026-08', batches: 1, without_status: 0, conflicts: 0, coverage: {}});
  assert.doesNotMatch(clear, /blocked/);
  assert.doesNotMatch(clear, /data-resolve-conflicts/);
});

test('rowFacts honors authoritative server good_valid even when exposure is zero', () => {
  const rowZeroExpBadLnd = statusChange('lnd-only', 'Actionable', GOOD, {
    exposure_bdt: 0, exposure_kl: 0, good_valid: false, issue: 'Good stock requires >10M RSL (rsl_days > 300)',
  });
  const facts = R.rowFacts(rowZeroExpBadLnd);
  assert.equal(facts.goodBlocked, true);
  assert.match(facts.useProblem, /rsl_days > 300/);
  assert.equal(R.sourceText('calculated'), 'Calculated from report');
  assert.equal(R.sourceText('calculated+notes'), 'Calculated from report + Draft note');
  assert.equal(R.failureAdvice('This run changed while you were reviewing. Refresh conflicts and try again.').kind, 'refresh-conflicts');
});

test('ConflictResolver validates per-row and bulk decisions, undo, filters, and escaping', () => {
  const data = {
    revision: 'rev-1',
    coverage: {units: {bdt: {conflict_known_total: 12000}, kl: {conflict_known_total: 0.45}}},
    rows: [
      {batch_index: 'b1', town: 'Dhaka', brand: 'B1', material_desc: 'SKU 1', rsl_days: 340, rsl_group: '> 10M',
        exposure_bdt: 10000, exposure_kl: 0.3, lnd_fc_bdt: 0, lnd_fc_kl: 0, lm_mitigation_status: GOOD,
        current_status: GOOD, action_plan: 'NPD remark', issue: 'Good stock has positive exposure or LND',
        suggested_status: 'Actionable', good_valid: false},
      {batch_index: 'b2', town: 'Chittagong', brand: 'B2', material_desc: 'SKU 2', rsl_days: 80, rsl_group: '< 3M',
        exposure_bdt: 2000, exposure_kl: 0.15, lnd_fc_bdt: 2000, lnd_fc_kl: 0.15, lm_mitigation_status: GOOD,
        current_status: GOOD, action_plan: null, issue: 'Good stock has positive exposure or LND',
        suggested_status: 'Not actionable', good_valid: false},
      {batch_index: 'b3', town: 'Sylhet', brand: 'B3', material_desc: 'SKU 3', rsl_days: 400, rsl_group: '> 10M',
        exposure_bdt: null, exposure_kl: 0, lnd_fc_bdt: null, lnd_fc_kl: 0, lm_mitigation_status: null,
        current_status: GOOD, action_plan: null, issue: 'Good stock has missing exposure amounts',
        suggested_status: null, good_valid: false},
    ],
  };
  assert.throws(() => new R.ConflictResolver({revision: ''}), /no row details/);
  assert.throws(() => new R.ConflictResolver({revision: 'r', rows: [{batch_index: 'x'}, {batch_index: 'x'}]}), /repeats or omits/);
  const resolver = new R.ConflictResolver(data);
  assert.equal(resolver.ready(), false);
  assert.throws(() => resolver.payload(), /at least one/);
  assert.throws(() => resolver.setStatus(0, GOOD), /non-Good/);
  assert.throws(() => resolver.applySuggested('   '), /shared reason/);
  // Apply suggested only populates rows with valid non-null suggestions (b1, b2), leaving b3 undecided.
  assert.equal(resolver.applySuggested('Verified exposure'), 2);
  assert.equal(resolver.decidedCount(), 2);
  assert.equal(resolver.remainingCount(), 1);
  assert.equal(resolver.ready(), true);
  assert.deepEqual(resolver.payload(), {
    revision: 'rev-1',
    decisions: {
      b1: {status: 'Actionable', reason: 'Verified exposure'},
      b2: {status: 'Not actionable', reason: 'Verified exposure'},
    },
  });
  // Undo restores undecided state cleanly.
  assert.equal(resolver.undoBulk(), 2);
  assert.equal(resolver.decidedCount(), 0);
  // Filtering by issue narrows bulk action scope.
  resolver.setIssueFilter('Good stock has missing exposure amounts');
  assert.deepEqual(resolver.matching().map(r => r.key), ['b3']);
  assert.deepEqual(resolver.applyBulkStatus(null, 'Missing valuation'), {applied: 1, cleared: 1});
  assert.deepEqual(resolver.payload().decisions, {b3: {status: null, reason: 'Missing valuation'}});
  resolver.setIssueFilter('');
  // Incomplete row blocks ready() until finished.
  resolver.setStatus(0, 'Incorrect Stock');
  assert.equal(resolver.ready(), false);
  assert.match(resolver.problem(0), /Give a reason/);
  resolver.setReason(0, 'Stock count mismatch');
  assert.equal(resolver.ready(), true);
  // Expiration blocks submission.
  resolver.expire();
  assert.equal(resolver.ready(), false);
  assert.throws(() => resolver.payload(), /changed while you were reviewing/);
  // Escaping hostile server text in conflict markup, plus LND unavailable + lm_action_plan visibility.
  const hostile = '<img src=x onerror="alert(1)">';
  const html = R.conflictMarkup(new R.ConflictResolver({
    revision: 'r', coverage: {},
    rows: [
      {...data.rows[0], batch_index: hostile, town: hostile, issue: hostile, action_plan: hostile, lm_action_plan: hostile},
      {...data.rows[2], exposure_bdt: 0, exposure_kl: 0, lnd_fc_bdt: null, lnd_fc_kl: 0, lm_action_plan: 'Prior month push'},
    ],
  }));
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&#60;img src=x onerror=&#34;alert\(1\)&#34;&#62;/);
  assert.match(html, /Plan: Prior month push/);
  assert.match(html, /<div class="pr-lnd"><small>LND:<\/small> <span class="pr-amount is-missing">Unavailable <small>BDT<\/small><\/span><span class="pr-amount">0 <small>KL<\/small><\/span><\/div>/);
});

test('remounting mountConflictResolver and mountReview disposes prior listeners cleanly', () => {
  function fakeContainer() {
    const makeNode = () => {
      const listeners = new Map();
      const children = new Map();
      const node = {
        value: '', textContent: '', hidden: false, disabled: false,
        classList: {toggle() {}},
        dataset: {},
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, new Set());
          listeners.get(type).add(fn);
        },
        removeEventListener(type, fn) {listeners.get(type)?.delete(fn);},
        dispatch(type, target) {for (const fn of [...(listeners.get(type) || [])]) fn({target});},
        querySelector(sel) {
          if (!children.has(sel)) children.set(sel, makeNode());
          return children.get(sel);
        },
        querySelectorAll() {return [];},
        listenerCount(type) {return listeners.get(type)?.size || 0;},
      };
      return node;
    };
    const root = makeNode();
    let host = null;
    Object.defineProperty(root, 'html', {
      set() {host = makeNode();},
      get() {return '';},
    });
    const origQ = root.querySelector.bind(root);
    root.querySelector = sel => sel === '.plan-review' ? host : origQ(sel);
    root.currentHost = () => host;
    return root;
  }

  const container = fakeContainer();
  const oneRow = new R.ConflictResolver({
    revision: 'r1', coverage: {},
    rows: [{batch_index: 'b1', exposure_bdt: 10, exposure_kl: 1, current_status: GOOD, issue: 'Positive'}],
  });
  R.mountConflictResolver(container, oneRow);
  const firstHost = container.currentHost();
  assert.equal(firstHost.listenerCount('change'), 1);

  const twoRows = new R.ConflictResolver({
    revision: 'r2', coverage: {},
    rows: [
      {batch_index: 'b1', exposure_bdt: 10, exposure_kl: 1, current_status: GOOD, issue: 'Positive'},
      {batch_index: 'b2', exposure_bdt: 20, exposure_kl: 2, current_status: GOOD, issue: 'Positive'},
    ],
  });
  R.mountConflictResolver(container, twoRows);
  const secondHost = container.currentHost();
  assert.equal(firstHost.listenerCount('change'), 0, 'prior host listeners disposed on remount');
  assert.equal(secondHost.listenerCount('change'), 1);
  // Editing row index 1 invokes only the second controller and never throws Unknown conflict row.
  secondHost.dispatch('change', {matches: s => s === 'select[data-cr-role="status"]', dataset: {i: '1'}, value: 'Actionable'});
  assert.equal(twoRows.decision(1).status, 'Actionable');
  assert.equal(oneRow.decisions.size, 0);

  // Same listener disposal guarantee for mountReview.
  const rev1 = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable')]));
  R.mountReview(container, rev1);
  const revHost1 = container.currentHost();
  assert.equal(secondHost.listenerCount('change'), 0);
  assert.equal(revHost1.listenerCount('change'), 1);
  const rev2 = new R.PlanReview(check([statusChange('b1', 'Actionable', 'Not actionable'), statusChange('b2', 'Actionable', 'Incorrect Stock')]));
  R.mountReview(container, rev2);
  const revHost2 = container.currentHost();
  assert.equal(revHost1.listenerCount('change'), 0);
  revHost2.dispatch('change', {matches: s => s === 'input[data-choice]', dataset: {i: '1'}, value: 'use'});
  assert.equal(rev2.decision(1).choice, 'use');
  assert.equal(rev1.decisions.size, 0);
});

test('ConflictResolver renders Rule A column, source, placeholder-clear hint, unavailable BDT chip and exact tooltips', () => {
  const resolver = new R.ConflictResolver({
    revision: 'rev-2',
    plan_state: 'plan_uploaded',
    plan_filename: 'oct.xlsx',
    conflict_exposure: {
      bdt: null, kl: 0.000045,
      bdt_known_rows: 0, bdt_missing_rows: 2,
      kl_known_rows: 2, kl_missing_rows: 0,
    },
    coverage: {units: {bdt: {conflict_known_total: 0}, kl: {conflict_known_total: 0.000045}}},
    rows: [
      {
        batch_index: 'adamjee-1', town: 'Adamjee', brand: 'PAEC', material_desc: 'PAEC 0TK', rsl_days: 232, rsl_group: '6M - 10M',
        exposure_bdt: null, exposure_kl: 0.000045, lnd_fc_bdt: 0, lnd_fc_kl: 0,
        lm_mitigation_status: null, lm_action_plan: null,
        current_status: GOOD, action_plan: 'RSL>10M_Good stock', action_plan_placeholder: true, source: 'returned',
        missing_inputs: ['Closing stock BDT'],
        issue: 'Good stock requires >10M RSL (rsl_days > 300); has positive exposure or LND',
        suggested_status: 'Actionable', good_valid: false,
      },
      {
        batch_index: 'agrabad-2', town: 'Agrabad', brand: 'PAEC', material_desc: 'PAEC 0TK', rsl_days: 400, rsl_group: '> 10M',
        exposure_bdt: null, exposure_kl: 0, lnd_fc_bdt: null, lnd_fc_kl: 0,
        lm_mitigation_status: 'Actionable', lm_action_plan: 'Sales Push',
        current_status: GOOD, action_plan: 'Real sales note', action_plan_placeholder: false, source: 'previous_exact',
        missing_inputs: [],
        issue: 'Good stock has missing exposure amounts',
        suggested_status: null, good_valid: false,
      },
    ],
  });
  const html = R.conflictMarkup(resolver);
  assert.match(html, /<th scope="col">Current &amp; source<\/th>/);
  assert.match(html, /<th scope="col">Calculated \(Rule A\)<\/th>/);
  assert.match(html, /<th scope="col">Conflict issue<\/th>/);
  assert.doesNotMatch(html, /<th scope="col">Last month<\/th>/);
  // All-missing BDT shows Unavailable BDT, never 0 BDT.
  assert.match(html, /Conflict exposure: Unavailable BDT · &#60; 0\.001 KL/);
  assert.match(html, /Workbook: oct\.xlsx/);
  // Null last-month renders em-dash, never Unclassified.
  assert.match(html, /Last month: —<\/small>/);
  assert.match(html, /Last month: Actionable · Plan: Sales Push/);
  // Source, placeholder clear hint, missing inputs, exact KL tooltip, and Rule A rationale all render.
  assert.match(html, /Source: Returned workbook/);
  assert.match(html, /Source: Carried from last month/);
  assert.match(html, /\(clears on resolve\)/);
  assert.match(html, /Missing: Closing stock BDT/);
  assert.match(html, /title="0\.000045 KL"/);
  assert.match(html, /Positive risk · &#62;90d RSL/);
  assert.match(html, /Insufficient evidence/);
  // Filtered search updates bulk button label to say "matching" (honest scope, never falsely "visible").
  resolver.setQuery('Returned workbook');
  assert.equal(resolver.matching().length, 1);
  assert.match(R.conflictMarkup(resolver), /Apply Rule A to 1 matching conflict/);
});

test('PlanReview renders RSL days, LND, last month reference and Rule A suggestion', () => {
  const review = new R.PlanReview(check([
    statusChange('b-full', 'Actionable', GOOD, {
      classification_conflict: true,
      issue: 'Good stock requires >10M RSL (rsl_days > 300); has positive exposure or LND',
      exposure_bdt: 0, exposure_kl: 0.000045, lnd_fc_bdt: 1200, lnd_fc_kl: 0,
      rsl_days: 232, lm_mitigation_status: 'Actionable', lm_action_plan: 'Sales Push',
      suggested_status: 'Actionable', good_valid: false,
    }),
  ]));
  const html = R.reviewMarkup(review, 'returned.xlsx');
  assert.match(html, /<th scope="col">Frozen risk<\/th>/);
  assert.match(html, /232d RSL/);
  assert.match(html, /<div class="pr-lnd"><small>LND:<\/small>/);
  assert.match(html, /Last month: Actionable · Plan: Sales Push/);
  assert.match(html, /Rule A: Actionable/);
  assert.match(html, /title="0\.000045 KL"/);
  review.setQuery('Sales Push');
  assert.equal(review.view().total, 1);
  // S6: searching LND numeric value finds the matching row.
  review.setQuery('1200');
  assert.equal(review.view().total, 1);
  review.setQuery('1,200');
  assert.equal(review.view().total, 1);
});

test('S3 & S4: fallback LM is distinguished from exact LM, history warnings render, and honest missing sources map cleanly', () => {
  assert.equal(R.sourceText('legacy_provisional'), 'Legacy provisional');
  assert.equal(R.sourceText('source_unavailable'), 'Source unavailable');
  assert.equal(R.sourceText(null), 'Source unavailable');

  const resolver = new R.ConflictResolver({
    revision: 'rev-s3',
    history_warning: 'Saved history saved-0000.xlsx has an unreadable or invalid report_date',
    coverage: {},
    rows: [
      {
        batch_index: 'fb-1', exposure_bdt: 500, exposure_kl: 0.1, lnd_fc_bdt: 0, lnd_fc_kl: 0,
        current_status: GOOD, source: 'legacy_provisional',
        lm_mitigation_status: 'Actionable', lm_action_plan: 'Rotate 40 cases', lm_fallback: true,
        issue: 'Good stock has positive exposure or LND', suggested_status: 'Actionable',
      },
      {
        batch_index: 'exact-2', exposure_bdt: 400, exposure_kl: 0.1, lnd_fc_bdt: 0, lnd_fc_kl: 0,
        current_status: GOOD, source: 'source_unavailable',
        lm_mitigation_status: 'Not actionable', lm_action_plan: 'Exact plan', lm_fallback: false,
        issue: 'Good stock has positive exposure or LND', suggested_status: 'Actionable',
      },
    ],
  });
  const html = R.conflictMarkup(resolver);
  assert.match(html, /Prior-month reference unavailable: Saved history saved-0000\.xlsx/);
  assert.match(html, /Last month \(matched batch, not exact\): Actionable · Plan: Rotate 40 cases/);
  assert.match(html, /Last month: Not actionable · Plan: Exact plan/);
  assert.match(html, /Source: Legacy provisional/);
  assert.match(html, /Source: Source unavailable/);

  const review = new R.PlanReview(check([
    statusChange('fb-rev', GOOD, 'Actionable', {
      classification_conflict: true,
      lm_mitigation_status: 'Actionable', lm_action_plan: 'Rotate 40 cases', lm_fallback: true,
      suggested_status: null,
    }),
  ]));
  const rhtml = R.reviewMarkup(review);
  assert.match(rhtml, /Last month \(matched batch, not exact\): Actionable · Plan: Rotate 40 cases/);
});

test('S5: bulk labels honestly name cross-page scope, exclude partial manual edits, and PlanReview scopes to matching rows', () => {
  // 58 conflicts where 56 match a town query (50 on page 1, 6 on page 2).
  const conflictRows = Array.from({length: 58}, (_, i) => ({
    batch_index: `c-${String(i).padStart(2, '0')}`,
    town: i < 56 ? 'Dhaka' : 'Sylhet',
    exposure_bdt: 1000 - i, exposure_kl: 0.1, lnd_fc_bdt: 0, lnd_fc_kl: 0,
    current_status: GOOD, issue: 'Good stock has positive exposure or LND', suggested_status: 'Actionable',
  }));
  const resolver = new R.ConflictResolver({revision: 'rev-58', coverage: {}, rows: conflictRows});
  assert.match(R.conflictMarkup(resolver), /Apply Rule A to all 58 conflicts across pages/);
  resolver.setQuery('Dhaka');
  assert.equal(resolver.matching().length, 56);
  assert.equal(resolver.view().items.length, 50);
  const filteredHtml = R.conflictMarkup(resolver);
  assert.match(filteredHtml, /Apply Rule A to all 56 matching conflicts across pages/);
  assert.doesNotMatch(filteredHtml, /visible conflict/);

  // Partial manual choice (status without reason) and completed manual choice must BOTH survive bulk actions.
  resolver.setStatus(0, 'Incorrect Stock');
  resolver.setStatus(1, 'Not actionable');
  resolver.setReason(1, 'Confirmed manual');
  assert.equal(resolver.problem(0), 'Give a reason for this resolution.');
  assert.equal(resolver.undecidedSuggested().length, 54);
  assert.equal(resolver.applySuggested('Bulk Rule A'), 54);
  assert.deepEqual(resolver.decision(0), {status: 'Incorrect Stock'});
  assert.deepEqual(resolver.decision(1), {status: 'Not actionable', reason: 'Confirmed manual'});
  assert.equal(resolver.decision(55).status, 'Actionable');
  assert.equal(resolver.decision(56), undefined);
  assert.equal(resolver.decision(57), undefined);
  assert.equal(resolver.undoBulk(), 54);
  assert.deepEqual(resolver.decision(0), {status: 'Incorrect Stock'});
  assert.deepEqual(resolver.decision(1), {status: 'Not actionable', reason: 'Confirmed manual'});
  assert.equal(resolver.decision(2), undefined);

  // applyBulkStatus also excludes partial started manual choices (reason-only or status-only).
  resolver.setReason(2, 'Investigating');
  assert.deepEqual(resolver.applyBulkStatus(null, 'Clear untouched'), {applied: 53, cleared: 53});
  assert.deepEqual(resolver.decision(0), {status: 'Incorrect Stock'});
  assert.deepEqual(resolver.decision(2), {reason: 'Investigating'});
  assert.equal(resolver.decision(3).status, null);

  // PlanReview: search matching only A leaves hidden rows B-D untouched for BOTH grouped actions.
  const reviewRows = [
    statusChange('A-routine', 'Actionable', 'Not actionable', {lm_action_plan: 'Alpha marker'}),
    statusChange('A-conflict', GOOD, 'Actionable', {classification_conflict: true, issue: 'Good stock has positive exposure or LND', lm_action_plan: 'Alpha marker'}),
    statusChange('B-routine', 'Actionable', 'Not actionable', {lm_action_plan: 'Other'}),
    statusChange('C-conflict', GOOD, 'Actionable', {classification_conflict: true, issue: 'Good stock has positive exposure or LND', lm_action_plan: 'Other'}),
    statusChange('D-routine', 'Actionable', 'Incorrect Stock', {lm_action_plan: 'Other'}),
  ];
  const review = new R.PlanReview(check(reviewRows));
  review.setQuery('Alpha marker');
  assert.deepEqual(review.eligible().map(r => r.key), ['A-routine']);
  assert.deepEqual(review.resolvableConflicts().map(r => r.key), ['A-conflict']);
  assert.match(R.reviewMarkup(review), /Use proposed for 1 matching eligible row/);
  assert.match(R.reviewMarkup(review), /Use proposed for 1 matching resolved conflict/);
  assert.equal(review.useEligible(), 1);
  assert.equal(review.useConflictResolutions(), 1);
  for (const hidden of ['B-routine', 'C-conflict', 'D-routine']) {
    assert.equal(review.decision(indexOf(review, hidden)), undefined, hidden + ' must stay undecided while filtered out');
  }

  // PlanReview: >50 matching eligible rows across pages says "across pages" and preserves started partial edits.
  const manyReview = new R.PlanReview(check(
    Array.from({length: 56}, (_, i) => statusChange(`r-${i}`, 'Actionable', 'Not actionable')),
  ));
  manyReview.setReason(0, 'Started note');
  assert.equal(manyReview.eligible().length, 55);
  assert.match(R.reviewMarkup(manyReview), /Use proposed for all 55 eligible rows across pages/);
  assert.equal(manyReview.useEligible(), 55);
  assert.deepEqual(manyReview.decision(0), {reason: 'Started note'});
});

test('S6: round-trippable exact numeric tooltips, separate invalid inputs, and explicit null Rule A / blank LM in PlanReview', () => {
  assert.equal(R.exactAmountTitle(0.000045678, 'KL'), '0.000045678 KL');
  assert.equal(R.exactAmountTitle(0.45678, 'BDT'), '0.45678 BDT');
  assert.equal(R.exactAmountTitle(1234.56, 'BDT'), '1234.56 BDT');

  const review = new R.PlanReview(check([
    statusChange('tiny-null', GOOD, 'Actionable', {
      classification_conflict: true,
      exposure_bdt: 0.45678, exposure_kl: 0.000045678, lnd_fc_bdt: 1234.56, lnd_fc_kl: 0,
      lm_mitigation_status: null, lm_action_plan: null, suggested_status: null,
    }),
  ]));
  const rhtml = R.reviewMarkup(review);
  assert.match(rhtml, /title="0\.000045678 KL"/);
  assert.match(rhtml, /title="0\.45678 BDT"/);
  assert.match(rhtml, /title="1234\.56 BDT"/);
  assert.match(rhtml, /Rule A: Insufficient evidence/);
  assert.match(rhtml, /Last month: —<\/small>/);

  const resolver = new R.ConflictResolver({
    revision: 'rev-s6', coverage: {},
    rows: [{
      batch_index: 'inv-1', exposure_bdt: 0, exposure_kl: 0, lnd_fc_bdt: 0, lnd_fc_kl: 0,
      current_status: GOOD, action_plan: GOOD, action_plan_placeholder: false,
      missing_inputs: ['Closing stock KL'],
      invalid_inputs: ['Closing stock BDT', 'Sales rate (avg_sec_m)'],
      issue: 'Good stock has incomplete source inputs', suggested_status: null,
    }],
  });
  const chtml = R.conflictMarkup(resolver);
  assert.match(chtml, /Missing: Closing stock KL/);
  assert.match(chtml, /Invalid: Closing stock BDT, Sales rate \(avg_sec_m\)/);
  // Server-authoritative action_plan_placeholder: false wins over client placeholder list.
  assert.doesNotMatch(chtml, /\(clears on resolve\)/);
  assert.deepEqual([...R.GOOD_PLAN_PLACEHOLDERS].sort(), ['good', 'good stock', 'rsl>10m_good stock']);
  resolver.setQuery('Sales rate');
  assert.equal(resolver.matching().length, 1);
});

test('B1: settlementMarkup distinguishes unavailable, genuine zero, mixed, and absent Unclassified exposure', () => {
  // All-unpriced Unclassified BDT must display Unavailable BDT, NEVER 0 BDT.
  const allUnpriced = R.settlementMarkup({
    month: '2026-11', batches: 2, without_status: 1, conflicts: 0,
    unclassified_exposure: {bdt: null, kl: 0.433333, bdt_known_rows: 0, bdt_missing_rows: 1, kl_known_rows: 1, kl_missing_rows: 0},
    coverage: {
      rows: 2, conflict_rows: 0, unclassified_rows: 1, unknown_status_rows: 0, incomplete_input_rows: 1,
      units: {
        bdt: {known_rows: 1, missing_rows: 1, known_total: 195000, unclassified_known_total: 0, unclassified_known_rows: 0, unclassified_missing_rows: 1},
        kl: {known_rows: 2, missing_rows: 0, known_total: 0.866666, unclassified_known_total: 0.433333, unclassified_known_rows: 1, unclassified_missing_rows: 0},
      },
    },
  });
  assert.match(allUnpriced, /Unclassified exposure<\/dt><dd>Unavailable BDT · 0\.433 KL<\/dd>/);
  assert.doesNotMatch(allUnpriced, /Unclassified exposure<\/dt><dd>0 BDT/);

  // Genuine zero Unclassified BDT displays 0 BDT explicitly.
  const genuineZero = R.settlementMarkup({
    month: '2026-11', batches: 1, without_status: 1, conflicts: 0,
    unclassified_exposure: {bdt: 0, kl: 0, bdt_known_rows: 1, bdt_missing_rows: 0, kl_known_rows: 1, kl_missing_rows: 0},
    coverage: {units: {bdt: {known_rows: 1, missing_rows: 0, unclassified_known_total: 0, unclassified_known_rows: 1, unclassified_missing_rows: 0},
      kl: {known_rows: 1, missing_rows: 0, unclassified_known_total: 0, unclassified_known_rows: 1, unclassified_missing_rows: 0}}},
  });
  assert.match(genuineZero, /Unclassified exposure<\/dt><dd>0 BDT · 0 KL<\/dd>/);

  // Mixed priced + unpriced Unclassified shows partial sum plus unavailable count.
  const mixed = R.settlementMarkup({
    month: '2026-11', batches: 2, without_status: 2, conflicts: 0,
    unclassified_exposure: {bdt: 2500, kl: 0.558, bdt_known_rows: 1, bdt_missing_rows: 1, kl_known_rows: 2, kl_missing_rows: 0},
    coverage: {units: {bdt: {known_rows: 1, missing_rows: 1, unclassified_known_total: 2500, unclassified_known_rows: 1, unclassified_missing_rows: 1},
      kl: {known_rows: 2, missing_rows: 0, unclassified_known_total: 0.558, unclassified_known_rows: 2, unclassified_missing_rows: 0}}},
  });
  assert.match(mixed, /Unclassified exposure<\/dt><dd>2,500 BDT \(1 unavailable\) · 0\.558 KL<\/dd>/);

  // Zero Unclassified rows omits the Unclassified exposure line.
  const none = R.settlementMarkup({
    month: '2026-11', batches: 1, without_status: 0, conflicts: 0,
    unclassified_exposure: {bdt: null, kl: null, bdt_known_rows: 0, bdt_missing_rows: 0, kl_known_rows: 0, kl_missing_rows: 0},
    coverage: {units: {bdt: {known_rows: 1, missing_rows: 0}, kl: {known_rows: 1, missing_rows: 0}}},
  });
  assert.doesNotMatch(none, /Unclassified exposure/);
});

test('S6: invalid non-numeric rsl_days renders Invalid RSL instead of NaNd RSL in both review and resolver', () => {
  assert.equal(R.rslText(232), '232d RSL');
  assert.equal(R.rslText(0), '0d RSL');
  assert.equal(R.rslText('bad'), 'Invalid RSL');
  assert.equal(R.rslText('bad', '3M - 6M'), 'Invalid RSL');
  assert.equal(R.rslText('   ', '3M - 6M'), '3M - 6M');
  assert.equal(R.rslText(null, '3M - 6M'), '3M - 6M');
  assert.equal(R.rslText(null), null);

  const resolver = new R.ConflictResolver({
    revision: 'rev-bad-rsl',
    coverage: {},
    rows: [
      {
        batch_index: 'bad-rsl-1', town: 'Dhaka', material_desc: 'Pack 100',
        rsl_days: 'bad', rsl_group: '3M - 6M',
        exposure_bdt: 12, exposure_kl: 1, lnd_fc_bdt: 0, lnd_fc_kl: 0,
        current_status: GOOD, issue: 'Good stock has positive exposure or LND; has incomplete source inputs',
        invalid_inputs: ['RSL days'], missing_inputs: [], suggested_status: null,
      },
      {
        batch_index: 'blank-rsl-2', town: 'Dhaka', material_desc: 'Pack 100',
        rsl_days: null, rsl_group: '3M - 6M',
        exposure_bdt: 12, exposure_kl: 1, lnd_fc_bdt: 0, lnd_fc_kl: 0,
        current_status: GOOD, issue: 'Good stock has positive exposure or LND; has incomplete source inputs',
        invalid_inputs: [], missing_inputs: ['RSL days'], suggested_status: null,
      },
    ],
  });
  const crHtml = R.conflictMarkup(resolver);
  assert.match(crHtml, /Invalid RSL/);
  assert.match(crHtml, /Invalid: RSL days/);
  assert.match(crHtml, /Missing: RSL days/);
  assert.doesNotMatch(crHtml, /NaNd RSL/);
  resolver.setQuery('invalid rsl');
  assert.deepEqual(resolver.matching().map(e => e.key), ['bad-rsl-1']);

  const review = new R.PlanReview(check([
    statusChange('bad-rsl-1', GOOD, 'Actionable', {
      classification_conflict: true, rsl_days: 'bad', suggested_status: null,
    }),
  ]));
  const prHtml = R.reviewMarkup(review);
  assert.match(prHtml, /Invalid RSL/);
  assert.doesNotMatch(prHtml, /NaNd RSL/);
  review.setQuery('invalid rsl');
  assert.deepEqual(review.matching().map(e => e.key), ['bad-rsl-1']);

  // F2: padded numeric strings match Polars strict numeric parsing (invalid/unavailable), unpadded strings parse.
  assert.equal(R.rslText(' 350 '), 'Invalid RSL');
  assert.equal(R.rslText('350'), '350d RSL');
  assert.equal(R.amountText('0 ', 'BDT'), null);
  assert.equal(R.amountText('0', 'BDT'), '0');
});
