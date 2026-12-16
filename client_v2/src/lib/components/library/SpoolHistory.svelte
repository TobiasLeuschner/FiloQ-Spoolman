<script module lang="ts">
	// Whether the history is shown. Kept for the session, so stepping through spools
	// does not fold it away again each time; folded by default, so a spool that is
	// only glanced at costs no extra requests.
	let open = $state(false);
</script>

<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   The export href is an API URL built from API_BASE, not an app route. */
	import SectionLabel from '../SectionLabel.svelte';
	import Pagination from '../Pagination.svelte';
	import Button from '../Button.svelte';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import Download from '@lucide/svelte/icons/download';
	import Plus from '@lucide/svelte/icons/plus';
	import {
		CATEGORIES,
		MANUAL_EVENTS,
		addEntry,
		exportUrl,
		fetchHistory,
		fetchSummary,
		type HistoryEvent,
		type HistoryFilters,
		type HistorySummary,
		type ManualEvent
	} from '$lib/api/history';
	import { isAbortError } from '$lib/api/http';
	import { keyPart } from '$lib/utils/messageKey';
	import { dateLocale, formatDateTime, formatShortDate } from '$lib/utils/datetime';
	import { weightAuto } from '$lib/utils/format';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import type { Spool } from '$lib/types';
	import * as m from '$lib/paraglide/messages';

	let { spool }: { spool: Spool } = $props();

	const KNOWN_SOURCES = [
		'web',
		'filoq-app',
		'api',
		'moonraker',
		'octoprint',
		'home-assistant',
		'scale',
		'stocktake',
		'import',
		'bulk',
		'restore',
		'system'
	];

	let category = $state('');
	let source = $state('');
	let dateFrom = $state('');
	let dateTo = $state('');
	let pageNo = $state(1);
	let pageSize = $state(20);

	let items = $state<HistoryEvent[]>([]);
	let total = $state(0);
	let summary = $state<HistorySummary | null>(null);
	let loading = $state(false);
	let failed = $state(false);
	let reload = $state(0);

	let adding = $state(false);
	let newType = $state<ManualEvent>('dried');
	let newComment = $state('');
	let saving = $state(false);

	/** A calendar day from a date input as the UTC instant its local midnight is. */
	function dayStart(ymd: string, plusDays = 0): string | undefined {
		if (!ymd) return undefined;
		const [y, mo, d] = ymd.split('-').map(Number);
		if (!y || !mo || !d) return undefined;
		return new Date(y, mo - 1, d + plusDays).toISOString();
	}

	let filters = $derived<HistoryFilters>({
		category,
		source,
		date_from: dayStart(dateFrom),
		// The "to" day is meant inclusively; the API's bound is exclusive.
		date_to: dayStart(dateTo, 1)
	});

	// A new spool starts on the first page with no filters.
	let lastSpoolId: string | number | undefined;
	$effect.pre(() => {
		if (spool.id !== lastSpoolId) {
			lastSpoolId = spool.id;
			category = '';
			source = '';
			dateFrom = '';
			dateTo = '';
			pageNo = 1;
			adding = false;
		}
	});

	$effect(() => {
		if (!open) return;
		// Read so that a live change to the spool (a print, a weighing) refreshes the view.
		void spool.remaining;
		void spool.location;
		void spool.archived;
		void reload;
		const id = spool.id;
		const f = filters;
		const offset = (pageNo - 1) * pageSize;
		const limit = pageSize;
		const ctl = new AbortController();
		loading = true;
		failed = false;
		Promise.all([fetchHistory(id, f, limit, offset, ctl.signal), fetchSummary(id, ctl.signal)])
			.then(([page, sum]) => {
				items = page.items;
				total = page.total;
				summary = sum;
				loading = false;
			})
			.catch((e) => {
				if (isAbortError(e, ctl.signal)) return;
				failed = true;
				loading = false;
			});
		return () => ctl.abort();
	});

	function resetPage() {
		pageNo = 1;
	}

	async function submitEntry(e: SubmitEvent) {
		e.preventDefault();
		saving = true;
		try {
			await addEntry(spool.id, newType, newComment.trim() || null);
			newComment = '';
			adding = false;
			pageNo = 1;
			reload++;
			toasts.success(m['history.added']());
		} catch (err) {
			toasts.error(m['history.addFailed']({ error: err instanceof Error ? err.message : String(err) }));
		} finally {
			saving = false;
		}
	}

	// --- labels ---------------------------------------------------------------

	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const eventLabel = (type: string) => messages[`history.event.${keyPart(type)}`]?.() ?? type;
	const categoryLabel = (cat: string) => messages[`history.category.${keyPart(cat)}`]?.() ?? cat;
	const sourceLabel = (src: string) => messages[`history.source.${src}`]?.() ?? src;

	function show(value: unknown): string {
		if (value === null || value === undefined || value === '') return '—';
		if (typeof value === 'number') return String(Math.round(value * 100) / 100);
		if (typeof value === 'object') return JSON.stringify(value);
		return String(value);
	}

	function signed(g: number): string {
		const rounded = Math.round(g * 10) / 10;
		return (rounded > 0 ? '+' : rounded < 0 ? '−' : '±') + weightAuto(Math.abs(rounded));
	}

	function money(value: number, cur: string): string {
		try {
			return new Intl.NumberFormat(dateLocale(), { style: 'currency', currency: cur }).format(value);
		} catch {
			return `${value.toFixed(2)} ${cur}`;
		}
	}

	function detail(ev: HistoryEvent): string {
		if (ev.category === 'consumption' && ev.consumed != null) {
			return m['history.detail.consumed']({ amount: weightAuto(ev.consumed) });
		}
		if (ev.weight_delta != null && ev.weight_delta !== 0) {
			return m['history.detail.weight']({ delta: signed(ev.weight_delta) });
		}
		if (ev.field) {
			return m['history.detail.changed']({
				field: ev.field,
				from: show(ev.old_value),
				to: show(ev.new_value)
			});
		}
		return '';
	}

	function actor(ev: HistoryEvent): string {
		if (ev.actor_kind === 'apikey' && ev.actor_name)
			return m['history.actor.apikey']({ name: ev.actor_name });
		if (ev.actor_name) return ev.actor_name;
		return '';
	}

	// --- weight chart -----------------------------------------------------------

	let chartWidth = $state(600);
	let W = $derived(Math.max(240, chartWidth));
	const H = 140;
	const PAD_L = 44;
	const PAD_R = 8;
	const PAD_T = 8;
	const PAD_B = 20;

	let chart = $derived.by(() => {
		const series = summary?.weight_series ?? [];
		if (series.length < 2) return null;
		const times = series.map((p) => new Date(p.date).getTime());
		const t0 = times[0];
		const t1 = Math.max(times[times.length - 1], t0 + 1);
		const maxW = Math.max(1, ...series.map((p) => p.remaining_weight));
		const x = (t: number) => PAD_L + ((t - t0) / (t1 - t0)) * (W - PAD_L - PAD_R);
		const y = (w: number) => PAD_T + (1 - Math.max(0, w) / maxW) * (H - PAD_T - PAD_B);
		// A step line: the weight holds until the next entry changes it.
		let d = `M${x(times[0]).toFixed(1)},${y(series[0].remaining_weight).toFixed(1)}`;
		for (let i = 1; i < series.length; i++) {
			d += `H${x(times[i]).toFixed(1)}V${y(series[i].remaining_weight).toFixed(1)}`;
		}
		const area = `${d}V${(H - PAD_B).toFixed(1)}H${PAD_L}Z`;
		return {
			d,
			area,
			maxLabel: weightAuto(maxW),
			first: formatShortDate(series[0].date),
			last: formatShortDate(series[series.length - 1].date),
			yTop: y(maxW),
			yBottom: H - PAD_B
		};
	});

	let costs = $derived(Object.entries(summary?.consumed_cost ?? {}));
	let printers = $derived(
		Object.entries(summary?.consumed_by_printer ?? {})
			.sort((a, b) => b[1] - a[1])
			.slice(0, 5)
	);
	let filtered = $derived(Boolean(category || source || dateFrom || dateTo));
</script>

<section class="history" aria-labelledby="history-toggle-{spool.id}">
	<SectionLabel>
		<button class="toggle" id="history-toggle-{spool.id}" aria-expanded={open} onclick={() => (open = !open)}>
			<span class="chev" class:open><ChevronRight size={13} /></span>
			{m['history.title']()}
		</button>
		{#snippet right()}
			{#if open}
				<span class="actions">
					{#if auth.canEdit}
						<button class="link" onclick={() => (adding = !adding)}>
							<Plus size={13} />
							{m['history.add']()}
						</button>
					{/if}
					<a class="link" href={exportUrl(spool.id, filters)} download>
						<Download size={13} />
						{m['history.exportCsv']()}
					</a>
				</span>
			{/if}
		{/snippet}
	</SectionLabel>

	{#if open}
		{#if adding}
			<form class="add" onsubmit={submitEntry}>
				<label>
					<span class="lbl">{m['history.addType']()}</span>
					<select bind:value={newType}>
						{#each MANUAL_EVENTS as t (t)}
							<option value={t}>{eventLabel(t)}</option>
						{/each}
					</select>
				</label>
				<label class="grow">
					<span class="lbl">{m['history.comment']()}</span>
					<input type="text" maxlength="1024" bind:value={newComment} />
				</label>
				<Button type="submit" disabled={saving || (newType === 'note' && !newComment.trim())}>
					{m['history.save']()}
				</Button>
				<Button variant="ghost" onclick={() => (adding = false)}>{m['history.cancel']()}</Button>
			</form>
		{/if}

		{#if summary}
			{#if !summary.complete}
				<p class="notice">
					{summary.history_since
						? m['history.incompleteSince']({ date: formatDateTime(summary.history_since) })
						: m['history.incomplete']()}
				</p>
			{/if}

			<div class="kpis">
				<div class="kpi">
					<div class="kpi-label">{m['history.kpi.consumed']()}</div>
					<div class="kpi-value">{weightAuto(summary.consumed)}</div>
				</div>
				<div class="kpi">
					<div class="kpi-label">{m['history.kpi.perDay']()}</div>
					<div class="kpi-value">
						{summary.consumed_per_day != null ? weightAuto(summary.consumed_per_day) : '—'}
					</div>
				</div>
				<div class="kpi">
					<div class="kpi-label">{m['history.kpi.value']()}</div>
					<div class="kpi-value">
						{#if costs.length === 0}—{:else}
							{#each costs as [cur, value], i (cur)}{#if i > 0}<br />{/if}{money(value, cur)}{/each}
						{/if}
					</div>
				</div>
				<div class="kpi">
					<div class="kpi-label">{m['history.kpi.entries']()}</div>
					<div class="kpi-value">{summary.event_count}</div>
				</div>
			</div>

			{#if printers.length > 0}
				<p class="by-printer">
					<span class="lbl">{m['history.byPrinter']()}</span>
					{#each printers as [name, grams], i (name)}{#if i > 0}
							·
						{/if}{name}: {weightAuto(grams)}{/each}
				</p>
			{/if}

			{#if chart}
				<figure class="chart" bind:clientWidth={chartWidth}>
					<svg viewBox="0 0 {W} {H}" role="img" aria-label={m['history.chartLabel']()}>
						<line class="axis" x1={PAD_L} x2={W - PAD_R} y1={chart.yBottom} y2={chart.yBottom} />
						<line class="grid" x1={PAD_L} x2={W - PAD_R} y1={chart.yTop} y2={chart.yTop} />
						<text class="tick" x={PAD_L - 6} y={chart.yTop + 4} text-anchor="end">{chart.maxLabel}</text>
						<text class="tick" x={PAD_L - 6} y={chart.yBottom} text-anchor="end">0</text>
						<text class="tick" x={PAD_L} y={H - 4}>{chart.first}</text>
						<text class="tick" x={W - PAD_R} y={H - 4} text-anchor="end">{chart.last}</text>
						<path class="area" d={chart.area} />
						<path class="line" d={chart.d} />
					</svg>
					<figcaption>{m['history.chartLabel']()}</figcaption>
				</figure>
			{/if}
		{/if}

		<div class="filters">
			<label>
				<span class="lbl">{m['history.filter.category']()}</span>
				<select bind:value={category} onchange={resetPage}>
					<option value="">{m['history.filter.all']()}</option>
					{#each CATEGORIES as c (c)}
						<option value={c}>{categoryLabel(c)}</option>
					{/each}
				</select>
			</label>
			<label>
				<span class="lbl">{m['history.filter.source']()}</span>
				<select bind:value={source} onchange={resetPage}>
					<option value="">{m['history.filter.all']()}</option>
					{#each KNOWN_SOURCES as s (s)}
						<option value={s}>{sourceLabel(s)}</option>
					{/each}
				</select>
			</label>
			<label>
				<span class="lbl">{m['history.filter.from']()}</span>
				<input type="date" bind:value={dateFrom} onchange={resetPage} />
			</label>
			<label>
				<span class="lbl">{m['history.filter.to']()}</span>
				<input type="date" bind:value={dateTo} onchange={resetPage} />
			</label>
		</div>

		{#if failed}
			<p class="empty" role="alert">{m['history.loadFailed']()}</p>
		{:else if loading && items.length === 0}
			<p class="empty" aria-busy="true">{m['history.loading']()}</p>
		{:else if items.length === 0}
			<p class="empty">{filtered ? m['history.emptyFiltered']() : m['history.empty']()}</p>
		{:else}
			<ol class="timeline" class:dim={loading}>
				{#each items as ev (ev.id)}
					<li class="entry cat-{ev.category}">
						<span class="dot" aria-hidden="true"></span>
						<div class="body">
							<div class="line1">
								<span class="what">{eventLabel(ev.event_type)}</span>
								{#if detail(ev)}<span class="detail">{detail(ev)}</span>{/if}
								<time class="when" datetime={ev.date}>{formatDateTime(ev.date)}</time>
							</div>
							<div class="line2">
								<span class="badge">{categoryLabel(ev.category)}</span>
								<span class="badge src">{sourceLabel(ev.source)}</span>
								{#if actor(ev)}<span>{actor(ev)}</span>{/if}
								{#if ev.printer}<span>{m['history.printer']({ name: ev.printer })}</span>{/if}
								{#if ev.job}<span>{m['history.job']({ name: ev.job })}</span>{/if}
								{#if ev.remaining_weight != null}
									<span>{m['history.remaining']({ amount: weightAuto(ev.remaining_weight) })}</span>
								{/if}
								{#if ev.cost != null && ev.currency}<span>{money(ev.cost, ev.currency)}</span>{/if}
							</div>
							{#if ev.comment}<p class="comment">{ev.comment}</p>{/if}
						</div>
					</li>
				{/each}
			</ol>
			{#if total > pageSize}
				<Pagination
					page={pageNo}
					{pageSize}
					{total}
					unit={m['history.unit']()}
					onpage={(p) => (pageNo = p)}
					onpagesize={(s) => {
						pageSize = s;
						pageNo = 1;
					}}
				/>
			{/if}
		{/if}
	{/if}
</section>

<style>
	.history {
		padding: 0 20px 16px;
		border-top: 1px solid var(--border-soft);
	}
	.toggle {
		all: unset;
		cursor: pointer;
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}
	.toggle:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
		border-radius: var(--radius-sm);
	}
	.chev {
		display: inline-flex;
		transition: transform 0.15s ease;
	}
	.chev.open {
		transform: rotate(90deg);
	}
	.actions {
		display: inline-flex;
		gap: 12px;
	}
	.link {
		all: unset;
		cursor: pointer;
		display: inline-flex;
		align-items: center;
		gap: 4px;
		font-size: 12px;
		color: var(--accent-link);
	}
	.link:hover {
		color: var(--accent-link-hover);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.lbl {
		display: block;
		font-size: 11px;
		color: var(--text-dim);
		margin-bottom: 2px;
	}
	select,
	input {
		font: inherit;
		font-size: 13px;
		color: var(--text);
		background: var(--input-bg);
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		padding: 4px 6px;
		max-width: 100%;
	}
	.add,
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
		align-items: flex-end;
		margin-bottom: 12px;
	}
	.add {
		padding: 10px;
		background: var(--surface-2);
		border-radius: var(--radius-md);
	}
	.grow {
		flex: 1 1 200px;
	}
	.grow input {
		width: 100%;
		box-sizing: border-box;
	}
	.notice {
		font-size: 12px;
		color: var(--text-muted);
		margin: 0 0 10px;
	}
	.kpis {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: 8px;
		margin-bottom: 10px;
	}
	.kpi {
		background: var(--surface-2);
		border-radius: var(--radius-md);
		padding: 8px 10px;
	}
	.kpi-label {
		font-size: 11px;
		color: var(--text-dim);
	}
	.kpi-value {
		font-size: 15px;
		font-weight: 600;
		margin-top: 2px;
	}
	.by-printer {
		font-size: 12px;
		color: var(--text-muted);
		margin: 0 0 10px;
	}
	.by-printer .lbl {
		display: inline;
		margin-right: 6px;
	}
	.chart {
		margin: 0 0 12px;
	}
	.chart svg {
		width: 100%;
		height: auto;
		display: block;
	}
	.chart figcaption {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}
	.axis {
		stroke: var(--border);
	}
	.grid {
		stroke: var(--border-soft);
		stroke-dasharray: 3 3;
	}
	.tick {
		font-size: 10px;
		fill: var(--text-dim);
	}
	.line {
		fill: none;
		stroke: var(--accent);
		stroke-width: 1.5;
	}
	.area {
		fill: var(--accent-wash);
		stroke: none;
	}
	.empty {
		font-size: 13px;
		color: var(--text-muted);
		margin: 8px 0;
	}
	.timeline {
		list-style: none;
		margin: 0 0 8px;
		padding: 0;
	}
	.timeline.dim {
		opacity: 0.6;
	}
	.entry {
		display: flex;
		gap: 10px;
		padding: 8px 0;
		border-bottom: 1px solid var(--border-soft);
	}
	.dot {
		flex: none;
		width: 8px;
		height: 8px;
		margin-top: 5px;
		border-radius: 50%;
		background: var(--text-faint);
	}
	.cat-consumption .dot {
		background: var(--accent);
	}
	.cat-correction .dot,
	.cat-stocktake .dot {
		background: var(--text-muted);
		box-shadow: 0 0 0 2px var(--surface) inset;
		border: 1px solid var(--text-muted);
	}
	.cat-refill .dot {
		background: var(--success);
	}
	.cat-lifecycle .dot {
		background: var(--danger);
	}
	.body {
		min-width: 0;
		flex: 1;
	}
	.line1 {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		align-items: baseline;
		font-size: 13px;
	}
	.what {
		font-weight: 600;
	}
	.detail {
		color: var(--text-2);
		overflow-wrap: anywhere;
	}
	.when {
		margin-left: auto;
		font-size: 12px;
		color: var(--text-dim);
		white-space: nowrap;
	}
	.line2 {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
	}
	.badge {
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		font-size: 11px;
	}
	.comment {
		font-size: 12px;
		margin: 4px 0 0;
		color: var(--text-2);
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	@container (max-width: 560px) {
		.kpis {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.chev {
			transition: none;
		}
	}
</style>
