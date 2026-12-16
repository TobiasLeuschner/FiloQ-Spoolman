<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   The export hrefs are API URLs built from API_BASE, not app routes. */
	import Card from '$components/Card.svelte';
	import Checkbox from '$components/Checkbox.svelte';
	import BarChart, { type Bar } from '$components/charts/BarChart.svelte';
	import LineChart, { type LinePoint } from '$components/charts/LineChart.svelte';
	import DonutChart, { type Slice } from '$components/charts/DonutChart.svelte';
	import Download from '@lucide/svelte/icons/download';
	import SlidersHorizontal from '@lucide/svelte/icons/sliders-horizontal';
	import {
		GROUPS,
		exportUrl,
		fetchConsumption,
		fetchInventory,
		fetchStock,
		type ConsumptionStats,
		type Granularity,
		type Group,
		type InventoryStats,
		type Money,
		type Report,
		type StatsFilters,
		type StatsRange,
		type StockStats
	} from '$lib/api/stats';
	import { getJson, getList, isAbortError } from '$lib/api/http';
	import { dateLocale, formatDateTime } from '$lib/utils/datetime';
	import { weightAuto } from '$lib/utils/format';
	import * as m from '$lib/paraglide/messages';

	// --- range ------------------------------------------------------------------

	const PRESETS = ['7d', '30d', '90d', '12m', 'ytd', 'custom'] as const;
	type Preset = (typeof PRESETS)[number];
	const AUTO_GRANULARITY: Record<Exclude<Preset, 'custom'>, Granularity> = {
		'7d': 'day',
		'30d': 'day',
		'90d': 'week',
		'12m': 'month',
		ytd: 'month'
	};
	const DAY = 86_400_000;

	let preset = $state<Preset>('30d');
	let customFrom = $state(isoDay(new Date(Date.now() - 30 * DAY)));
	let customTo = $state(isoDay(new Date()));
	let granularityChoice = $state<Granularity | 'auto'>('auto');
	let groupBy = $state<Group>('material');
	let compare = $state(false);
	let filters = $state<StatsFilters>({ material: '', vendor_id: '', location: '' });

	function isoDay(d: Date): string {
		const p = (n: number) => String(n).padStart(2, '0');
		return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
	}
	function localMidnight(ymd: string, plusDays = 0): Date {
		const [y, mo, d] = ymd.split('-').map(Number);
		return new Date(y, mo - 1, d + plusDays);
	}

	const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

	let range = $derived.by<StatsRange>(() => {
		const today = new Date();
		const tomorrow = localMidnight(isoDay(today), 1);
		let from: Date;
		let to = tomorrow;
		switch (preset) {
			case '7d':
				from = localMidnight(isoDay(today), -6);
				break;
			case '30d':
				from = localMidnight(isoDay(today), -29);
				break;
			case '90d':
				from = localMidnight(isoDay(today), -89);
				break;
			case '12m':
				from = new Date(today.getFullYear() - 1, today.getMonth() + 1, 1);
				break;
			case 'ytd':
				from = new Date(today.getFullYear(), 0, 1);
				break;
			default:
				from = localMidnight(customFrom);
				to = localMidnight(customTo, 1);
		}
		const days = (to.getTime() - from.getTime()) / DAY;
		const auto: Granularity =
			preset !== 'custom'
				? AUTO_GRANULARITY[preset]
				: days <= 45
					? 'day'
					: days <= 180
						? 'week'
						: days <= 1100
							? 'month'
							: 'year';
		return {
			date_from: from.toISOString(),
			date_to: to.toISOString(),
			granularity: granularityChoice === 'auto' ? auto : granularityChoice,
			tz
		};
	});
	let rangeValid = $derived(
		preset !== 'custom' || (Boolean(customFrom) && Boolean(customTo) && customFrom <= customTo)
	);

	// --- widgets ------------------------------------------------------------------
	// Which cards are shown, per browser.

	const WIDGETS = ['kpis', 'consumption', 'groups', 'stock', 'filaments', 'quality'] as const;
	type Widget = (typeof WIDGETS)[number];
	const WIDGET_KEY = 'filoq.statistics.hidden';

	function loadHidden(): Widget[] {
		try {
			const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(WIDGET_KEY) : null;
			const list = raw ? (JSON.parse(raw) as unknown) : [];
			return Array.isArray(list) ? (list.filter((w) => WIDGETS.includes(w as Widget)) as Widget[]) : [];
		} catch {
			return [];
		}
	}
	let hidden = $state<Widget[]>(loadHidden());
	let customizing = $state(false);
	let showTables = $state(false);
	const shown = (w: Widget) => !hidden.includes(w);
	function toggleWidget(w: Widget, on: boolean) {
		hidden = on ? hidden.filter((x) => x !== w) : [...hidden, w];
		try {
			localStorage.setItem(WIDGET_KEY, JSON.stringify(hidden));
		} catch {
			/* private mode: just not remembered */
		}
	}
	const messages = m as unknown as Record<string, ((p?: Record<string, unknown>) => string) | undefined>;
	const msg = (key: string, fallback: string) => messages[key]?.() ?? fallback;

	// --- filter options -------------------------------------------------------------

	let materials = $state<string[]>([]);
	let locations = $state<string[]>([]);
	let vendors = $state<{ id: number; name: string }[]>([]);
	$effect(() => {
		const ctl = new AbortController();
		Promise.all([
			getJson<string[]>('/material', {}, ctl.signal),
			getJson<string[]>('/location', {}, ctl.signal),
			getList('/vendor', { sort: 'name:asc' }, ctl.signal)
		])
			.then(([mat, loc, ven]) => {
				materials = mat.filter(Boolean).sort((a, b) => a.localeCompare(b));
				locations = loc.filter(Boolean).sort((a, b) => a.localeCompare(b));
				vendors = (ven.items as { id: number; name: string }[]).map((v) => ({ id: v.id, name: v.name }));
			})
			.catch(() => {
				/* the filters simply offer nothing */
			});
		return () => ctl.abort();
	});

	// --- data -------------------------------------------------------------------------

	let inv = $state<InventoryStats | null>(null);
	let cons = $state<ConsumptionStats | null>(null);
	let stock = $state<StockStats | null>(null);
	let loading = $state(true);
	let error = $state('');

	$effect(() => {
		if (!rangeValid) return;
		const f = { ...filters };
		const r = range;
		const g = groupBy;
		const c = compare;
		const ctl = new AbortController();
		loading = true;
		error = '';
		Promise.all([
			fetchInventory(f, ctl.signal),
			fetchConsumption(f, r, g, c, ctl.signal),
			fetchStock(f, r, ctl.signal)
		])
			.then(([i, co, st]) => {
				inv = i;
				cons = co;
				stock = st;
				loading = false;
			})
			.catch((e) => {
				if (isAbortError(e, ctl.signal)) return;
				error = e instanceof Error ? e.message : String(e);
				loading = false;
			});
		return () => ctl.abort();
	});

	// --- formatting -------------------------------------------------------------------

	function money(value: number, cur: string): string {
		try {
			return new Intl.NumberFormat(dateLocale(), { style: 'currency', currency: cur }).format(value);
		} catch {
			return `${value.toFixed(2)} ${cur}`;
		}
	}
	/** Amounts per currency, each on its own: never summed across currencies. */
	function moneyList(amounts: Money | null | undefined): string[] {
		const list = Object.entries(amounts ?? {}).sort((a, b) => b[1] - a[1]);
		return list.length ? list.map(([cur, v]) => money(v, cur)) : ['—'];
	}
	function periodLabel(start: string, granularity: Granularity): string {
		const d = localMidnight(start);
		switch (granularity) {
			case 'day':
				return new Intl.DateTimeFormat(dateLocale(), { day: 'numeric', month: 'short' }).format(d);
			case 'week':
				return m['statistics.week']({
					date: new Intl.DateTimeFormat(dateLocale(), { day: 'numeric', month: 'short' }).format(d)
				});
			case 'month':
				return new Intl.DateTimeFormat(dateLocale(), { month: 'short', year: '2-digit' }).format(d);
			default:
				return String(d.getFullYear());
		}
	}
	const pctFmt = (share: number) =>
		new Intl.NumberFormat(dateLocale(), { style: 'percent', maximumFractionDigits: 1 }).format(share);
	function groupLabel(key: string, label: string): string {
		if (!key) return m['statistics.unknown']();
		if (groupBy === 'source') return msg(`history.source.${key}`, label);
		return label;
	}

	// --- derived chart data ----------------------------------------------------------------

	let bars = $derived<Bar[]>(
		(cons?.series ?? []).map((p) => ({
			label: periodLabel(p.start, cons!.granularity),
			value: p.consumed,
			tooltip: `${periodLabel(p.start, cons!.granularity)}: ${weightAuto(p.consumed)}${
				Object.keys(p.cost).length ? ' · ' + moneyList(p.cost).join(' · ') : ''
			}`
		}))
	);
	let stockPoints = $derived<LinePoint[]>(
		(stock?.series ?? []).map((p) => ({
			label: periodLabel(p.start, stock!.granularity),
			value: p.remaining_weight ?? null,
			tooltip:
				p.remaining_weight == null
					? `${periodLabel(p.start, stock!.granularity)}: ${m['statistics.noData']()}`
					: `${periodLabel(p.start, stock!.granularity)}: ${weightAuto(p.remaining_weight)}${
							p.value ? ' · ' + moneyList(p.value).join(' · ') : ''
						}`
		}))
	);
	const MAX_SLICES = 7;
	let slices = $derived.by<Slice[]>(() => {
		const groups = (cons?.groups ?? []).filter((g) => g.consumed > 0);
		const head = groups.slice(0, MAX_SLICES).map((g) => ({
			key: g.key || '∅',
			label: groupLabel(g.key, g.label),
			value: g.consumed,
			detail: `${weightAuto(g.consumed)} · ${pctFmt(g.share)}`,
			other: !g.key
		}));
		const rest = groups.slice(MAX_SLICES);
		if (rest.length) {
			const sum = rest.reduce((s, g) => s + g.consumed, 0);
			const share = rest.reduce((s, g) => s + g.share, 0);
			head.push({
				key: '__other',
				label: m['statistics.other']({ count: rest.length }),
				value: sum,
				detail: `${weightAuto(sum)} · ${pctFmt(share)}`,
				other: true
			});
		}
		return head;
	});

	let change = $derived.by(() => {
		if (!cons?.previous) return null;
		const prev = cons.previous.consumed;
		if (prev <= 0) return null;
		return (cons.consumed - prev) / prev;
	});

	let quality = $derived.by(() => {
		const notes: string[] = [];
		const dq = cons?.data_quality;
		const since = dq?.history_since ?? inv?.data_quality.history_since;
		if (since) notes.push(m['statistics.quality.since']({ date: formatDateTime(since) }));
		if (dq?.partial) notes.push(m['statistics.quality.partial']());
		const noPrice = inv?.data_quality.spools_without_price;
		if (noPrice) notes.push(m['statistics.quality.noPrice']({ count: noPrice }));
		const noWeight = inv?.data_quality.spools_without_weight;
		if (noWeight) notes.push(m['statistics.quality.noWeight']({ count: noWeight }));
		if (dq?.unvalued_consumption) {
			notes.push(m['statistics.quality.unvalued']({ amount: weightAuto(dq.unvalued_consumption) }));
		}
		if (groupBy === 'printer' && dq?.consumption_without_printer) {
			notes.push(m['statistics.quality.noPrinter']({ amount: weightAuto(dq.consumption_without_printer) }));
		}
		if (filters.location) notes.push(m['statistics.quality.locationNow']());
		return notes;
	});

	const REPORTS: Report[] = ['consumption', 'groups', 'stock', 'spool-values', 'inventory'];
</script>

<svelte:head>
	<title>{m['documentTitle.statistics']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<div class="head">
			<div>
				<h1 class="title">{m['statistics.header']()}</h1>
				<p class="desc">{m['statistics.desc']()}</p>
			</div>
			<button class="link" aria-expanded={customizing} onclick={() => (customizing = !customizing)}>
				<SlidersHorizontal size={14} />
				{m['statistics.customize']()}
			</button>
		</div>

		{#if customizing}
			<Card>
				<div class="custom">
					{#each WIDGETS as w (w)}
						<Checkbox
							label={msg(`statistics.widget.${w}`, w)}
							checked={shown(w)}
							onchange={(on: boolean) => toggleWidget(w, on)}
						/>
					{/each}
					<Checkbox label={m['statistics.showTables']()} bind:checked={showTables} />
				</div>
			</Card>
		{/if}

		<div class="filters" role="group" aria-label={m['statistics.filters']()}>
			<label class="field">
				<span class="field-label">{m['statistics.range']()}</span>
				<select class="ctl" bind:value={preset}>
					{#each PRESETS as p (p)}
						<option value={p}>{msg(`statistics.preset.${p}`, p)}</option>
					{/each}
				</select>
			</label>
			{#if preset === 'custom'}
				<label class="field">
					<span class="field-label">{m['statistics.from']()}</span>
					<input class="ctl" type="date" bind:value={customFrom} max={customTo} />
				</label>
				<label class="field">
					<span class="field-label">{m['statistics.to']()}</span>
					<input class="ctl" type="date" bind:value={customTo} min={customFrom} />
				</label>
			{/if}
			<label class="field">
				<span class="field-label">{m['statistics.granularity']()}</span>
				<select class="ctl" bind:value={granularityChoice}>
					{#each ['auto', 'day', 'week', 'month', 'year'] as g (g)}
						<option value={g}>{msg(`statistics.granularityOption.${g}`, g)}</option>
					{/each}
				</select>
			</label>
			<label class="field">
				<span class="field-label">{m['statistics.groupBy']()}</span>
				<select class="ctl" bind:value={groupBy}>
					{#each GROUPS as g (g)}
						<option value={g}>{msg(`statistics.group.${g}`, g)}</option>
					{/each}
				</select>
			</label>
			<label class="field">
				<span class="field-label">{m['statistics.group.material']()}</span>
				<select class="ctl" bind:value={filters.material}>
					<option value="">{m['statistics.all']()}</option>
					{#each materials as mat (mat)}<option value={mat}>{mat}</option>{/each}
				</select>
			</label>
			<label class="field">
				<span class="field-label">{m['statistics.group.vendor']()}</span>
				<select class="ctl" bind:value={filters.vendor_id}>
					<option value="">{m['statistics.all']()}</option>
					{#each vendors as v (v.id)}<option value={String(v.id)}>{v.name}</option>{/each}
				</select>
			</label>
			<label class="field">
				<span class="field-label">{m['statistics.group.location']()}</span>
				<select class="ctl" bind:value={filters.location}>
					<option value="">{m['statistics.all']()}</option>
					{#each locations as loc (loc)}<option value={loc}>{loc}</option>{/each}
				</select>
			</label>
			<Checkbox label={m['statistics.compare']()} bind:checked={compare} />
		</div>

		{#if !rangeValid}
			<p class="notice" role="alert">{m['statistics.badRange']()}</p>
		{:else if error}
			<p class="notice" role="alert">{m['statistics.loadFailed']({ error })}</p>
		{:else if !inv || !cons || !stock}
			<p class="notice" aria-busy="true">{m['statistics.loading']()}</p>
		{:else}
			<div class="content" class:busy={loading} aria-busy={loading}>
				{#if shown('kpis')}
					<div class="kpis">
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.stock']()}</div>
							<div class="kpi-value">{weightAuto(inv.remaining_weight)}</div>
							<div class="kpi-sub">{m['statistics.kpi.spools']({ count: inv.active_spools })}</div>
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.stockValue']()}</div>
							{#each moneyList(inv.stock_value) as line, i (i)}<div class="kpi-value">{line}</div>{/each}
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.consumed']()}</div>
							<div class="kpi-value">{weightAuto(cons.consumed)}</div>
							{#if compare && cons.previous}
								<div class="kpi-sub">
									{#if change !== null}
										<span class:up={change > 0} class:down={change < 0}
											>{change > 0 ? '▲' : change < 0 ? '▼' : '='} {pctFmt(Math.abs(change))}</span
										>
									{/if}
									{m['statistics.kpi.previous']({ amount: weightAuto(cons.previous.consumed) })}
								</div>
							{/if}
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.cost']()}</div>
							{#each moneyList(cons.cost) as line, i (i)}<div class="kpi-value">{line}</div>{/each}
							{#if compare && cons.previous}
								<div class="kpi-sub">
									{m['statistics.kpi.previous']({ amount: moneyList(cons.previous.cost).join(' · ') })}
								</div>
							{/if}
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.average']()}</div>
							<div class="kpi-value">
								{cons.average_per_day != null
									? m['statistics.kpi.perDay']({ amount: weightAuto(cons.average_per_day) })
									: '—'}
							</div>
							{#if cons.average_per_month != null}
								<div class="kpi-sub">
									{m['statistics.kpi.perMonth']({ amount: weightAuto(cons.average_per_month) })}
								</div>
							{/if}
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.attention']()}</div>
							<div class="kpi-value">
								{m['statistics.kpi.nearlyEmpty']({ count: inv.nearly_empty_spools })}
							</div>
							<div class="kpi-sub">
								{m['statistics.kpi.emptyUnused']({ empty: inv.empty_spools, unused: inv.unused_spools })}
							</div>
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.pricePerKg']()}</div>
							{#each moneyList(inv.average_price_per_kg) as line, i (i)}<div class="kpi-value">
									{line}
								</div>{/each}
						</div>
						<div class="kpi">
							<div class="kpi-label">{m['statistics.kpi.purchase']()}</div>
							{#each moneyList(inv.purchase_cost) as line, i (i)}<div class="kpi-value">{line}</div>{/each}
							<div class="kpi-sub">{m['statistics.kpi.archived']({ count: inv.archived_spools })}</div>
						</div>
					</div>
				{/if}

				{#if shown('consumption')}
					<Card>
						<section class="widget" aria-labelledby="w-consumption">
							<div class="w-head">
								<h2 id="w-consumption">{m['statistics.widget.consumption']()}</h2>
							</div>
							{#if cons.consumed <= 0}
								<p class="empty">{m['statistics.noConsumption']()}</p>
							{:else}
								<BarChart
									{bars}
									format={(v) => weightAuto(v)}
									ariaLabel={m['statistics.widget.consumption']()}
								/>
							{/if}
							{#if showTables}
								<table>
									<thead
										><tr
											><th>{m['statistics.period']()}</th><th>{m['statistics.consumed']()}</th><th
												>{m['statistics.value']()}</th
											></tr
										></thead
									>
									<tbody>
										{#each cons.series as p (p.period)}
											<tr
												><td>{periodLabel(p.start, cons.granularity)}</td><td>{weightAuto(p.consumed)}</td><td
													>{moneyList(p.cost).join(' · ')}</td
												></tr
											>
										{/each}
									</tbody>
								</table>
							{/if}
						</section>
					</Card>
				{/if}

				{#if shown('groups')}
					<Card>
						<section class="widget" aria-labelledby="w-groups">
							<div class="w-head">
								<h2 id="w-groups">
									{m['statistics.byGroup']({ group: msg(`statistics.group.${groupBy}`, groupBy) })}
								</h2>
							</div>
							{#if slices.length === 0}
								<p class="empty">{m['statistics.noConsumption']()}</p>
							{:else}
								<DonutChart
									{slices}
									center={weightAuto(cons.consumed)}
									ariaLabel={m['statistics.byGroup']({ group: msg(`statistics.group.${groupBy}`, groupBy) })}
								/>
							{/if}
							{#if showTables && cons.groups.length}
								<table>
									<thead
										><tr
											><th>{msg(`statistics.group.${groupBy}`, groupBy)}</th><th
												>{m['statistics.consumed']()}</th
											><th>{m['statistics.share']()}</th><th>{m['statistics.value']()}</th></tr
										></thead
									>
									<tbody>
										{#each cons.groups as g (g.key)}
											<tr
												><td>{groupLabel(g.key, g.label)}</td><td>{weightAuto(g.consumed)}</td><td
													>{pctFmt(g.share)}</td
												><td>{moneyList(g.cost).join(' · ')}</td></tr
											>
										{/each}
									</tbody>
								</table>
							{/if}
						</section>
					</Card>
				{/if}

				{#if shown('stock')}
					<Card>
						<section class="widget" aria-labelledby="w-stock">
							<div class="w-head">
								<h2 id="w-stock">{m['statistics.widget.stock']()}</h2>
							</div>
							<LineChart
								points={stockPoints}
								format={(v) => weightAuto(v)}
								ariaLabel={m['statistics.widget.stock']()}
							/>
							{#if showTables}
								<table>
									<thead
										><tr
											><th>{m['statistics.period']()}</th><th>{m['statistics.kpi.stock']()}</th><th
												>{m['statistics.value']()}</th
											></tr
										></thead
									>
									<tbody>
										{#each stock.series as p (p.period)}
											<tr
												><td>{periodLabel(p.start, stock.granularity)}</td><td
													>{p.remaining_weight == null ? '—' : weightAuto(p.remaining_weight)}</td
												><td>{p.value ? moneyList(p.value).join(' · ') : '—'}</td></tr
											>
										{/each}
									</tbody>
								</table>
							{/if}
						</section>
					</Card>
				{/if}

				{#if shown('filaments')}
					<div class="two">
						<Card>
							<section class="widget" aria-labelledby="w-top">
								<h2 id="w-top">{m['statistics.topFilaments']()}</h2>
								{#if cons.top_filaments.length === 0}
									<p class="empty">{m['statistics.noConsumption']()}</p>
								{:else}
									<ol class="rank">
										{#each cons.top_filaments as f (f.filament_id)}
											<li>
												<span class="name">{f.label}</span><span class="num">{weightAuto(f.consumed)}</span>
											</li>
										{/each}
									</ol>
								{/if}
							</section>
						</Card>
						<Card>
							<section class="widget" aria-labelledby="w-least">
								<h2 id="w-least">{m['statistics.leastUsed']()}</h2>
								{#if cons.least_used_filaments.length === 0}
									<p class="empty">{m['statistics.nothing']()}</p>
								{:else}
									<ol class="rank">
										{#each cons.least_used_filaments as f (f.filament_id)}
											<li>
												<span class="name">{f.label}</span><span class="num">{weightAuto(f.consumed)}</span>
											</li>
										{/each}
									</ol>
								{/if}
							</section>
						</Card>
					</div>
				{/if}

				{#if shown('quality') && quality.length}
					<Card>
						<section class="widget" aria-labelledby="w-quality">
							<h2 id="w-quality">{m['statistics.widget.quality']()}</h2>
							<ul class="quality">
								{#each quality as note, i (i)}<li>{note}</li>{/each}
							</ul>
						</section>
					</Card>
				{/if}

				<div class="exports">
					<span class="field-label">{m['statistics.export']()}</span>
					{#each REPORTS as r (r)}
						<a class="link" href={exportUrl(r, filters, range, groupBy)} download>
							<Download size={13} />
							{msg(`statistics.report.${r}`, r)}
						</a>
					{/each}
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-height: 0;
		padding: 22px 24px 48px;
	}
	.wrap {
		max-width: 1100px;
		margin: 0 auto;
		display: flex;
		flex-direction: column;
		gap: 14px;
	}
	.head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 12px;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
		margin: 0;
	}
	.desc {
		margin: 3px 0 0;
		font-size: 12px;
		color: var(--text-dim);
	}
	.link {
		all: unset;
		cursor: pointer;
		display: inline-flex;
		align-items: center;
		gap: 5px;
		font-size: 12.5px;
		color: var(--accent-link);
		min-height: 32px;
	}
	.link:hover {
		color: var(--accent-link-hover);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
		border-radius: var(--radius-sm);
	}
	.custom {
		display: flex;
		flex-wrap: wrap;
		gap: 0 18px;
		padding: 6px 12px;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 10px 14px;
		align-items: flex-end;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
	.field-label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.ctl {
		height: 44px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		max-width: 220px;
	}
	.ctl:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 1px;
	}
	.notice,
	.empty {
		font-size: 13px;
		color: var(--text-muted);
		margin: 6px 0;
	}
	.content {
		display: flex;
		flex-direction: column;
		gap: 14px;
		transition: opacity 0.15s;
	}
	.content.busy {
		opacity: 0.6;
	}
	.kpis {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(200px, 45%), 1fr));
		gap: 10px;
	}
	.kpi {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius-lg);
		padding: 12px 14px;
	}
	.kpi-label {
		font-size: 11.5px;
		color: var(--text-dim);
		margin-bottom: 4px;
	}
	.kpi-value {
		font-size: 20px;
		font-weight: 600;
		font-variant-numeric: tabular-nums;
	}
	.kpi-sub {
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 3px;
	}
	/* Up and down are not good or bad here (more printing is not a problem), so they
	   stay in text inks with an arrow rather than status colours. */
	.up,
	.down {
		color: var(--text-2);
		margin-right: 4px;
	}
	.widget {
		padding: 14px 16px;
	}
	.w-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	h2 {
		font-size: 13px;
		font-weight: 600;
		margin: 0 0 10px;
	}
	.two {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 14px;
	}
	.rank {
		margin: 0;
		padding-left: 20px;
		font-size: 13px;
	}
	.rank li {
		padding: 3px 0;
	}
	.rank li > span {
		display: inline-flex;
	}
	.rank .name {
		max-width: 70%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		vertical-align: bottom;
	}
	.rank .num {
		float: right;
		color: var(--text-muted);
		font-variant-numeric: tabular-nums;
	}
	.quality {
		margin: 0;
		padding-left: 18px;
		font-size: 12.5px;
		color: var(--text-muted);
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 12.5px;
		margin-top: 12px;
	}
	th,
	td {
		text-align: left;
		padding: 4px 6px;
		border-bottom: 1px solid var(--border-soft);
	}
	th {
		color: var(--text-dim);
		font-weight: 500;
	}
	td:not(:first-child),
	th:not(:first-child) {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	.exports {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 14px;
		align-items: center;
	}
	@media (max-width: 720px) {
		.page {
			padding: 16px 12px 40px;
		}
		.two {
			grid-template-columns: 1fr;
		}
		.ctl {
			max-width: none;
		}
		.field {
			flex: 1 1 140px;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.content {
			transition: none;
		}
	}
</style>
