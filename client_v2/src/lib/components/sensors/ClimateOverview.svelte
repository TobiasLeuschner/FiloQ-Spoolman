<script lang="ts">
	// What the sensors read: one card per assignment with the latest values and the humidity and
	// temperature over a chosen period. Readable by everyone who can read.
	import Card from '../Card.svelte';
	import LineChart, { type LinePoint } from '../charts/LineChart.svelte';
	import * as api from '$lib/api/sensors';
	import { formatDateTime } from '$lib/utils/datetime';
	import { locationHref, libraryHref } from '$lib/library/params';
	import { getLocale } from '$lib/paraglide/runtime';
	import * as m from '$lib/paraglide/messages';

	let { admin = false, onsetup }: { admin?: boolean; onsetup?: () => void } = $props();

	const RANGES = [24, 24 * 7, 24 * 30, 24 * 90] as const;
	let hours = $state<number>(24 * 7);
	let list = $state<api.Binding[]>([]);
	let histories = $state<Record<number, api.ClimateHistory>>({});
	let loaded = $state(false);
	let failed = $state(false);

	$effect(() => {
		const ctl = new AbortController();
		api
			.bindings(ctl.signal)
			.then((b) => {
				list = b;
				loaded = true;
			})
			.catch(() => {
				if (!ctl.signal.aborted) failed = true;
			});
		return () => ctl.abort();
	});

	$effect(() => {
		const span = hours;
		const ids = list.map((b) => b.id);
		const ctl = new AbortController();
		Promise.all(ids.map((id) => api.history(id, span, ctl.signal)))
			.then((all) => {
				const next: Record<number, api.ClimateHistory> = {};
				all.forEach((h, i) => (next[ids[i]] = h));
				histories = next;
			})
			.catch(() => {});
		return () => ctl.abort();
	});

	function rangeLabel(h: number): string {
		if (h === 24) return m['sensors.range.day']();
		return m['sensors.range.days']({ days: h / 24 });
	}

	const number = (v: number) => new Intl.NumberFormat(getLocale(), { maximumFractionDigits: 1 }).format(v);
	const percent = (v: number) => `${number(v)} %`;
	const celsius = (v: number) => `${number(v)} °C`;

	function pointLabel(at: string): string {
		const d = new Date(at.endsWith('Z') ? at : `${at}Z`);
		const opts: Intl.DateTimeFormatOptions =
			hours <= 24 ? { hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short' };
		return new Intl.DateTimeFormat(getLocale(), opts).format(d);
	}

	function series(h: api.ClimateHistory | undefined, key: 'humidity' | 'temperature'): LinePoint[] {
		const fmt = key === 'humidity' ? percent : celsius;
		return (h?.points ?? []).map((p) => {
			const value = p[key] ?? null;
			return {
				label: pointLabel(p.at),
				value,
				tooltip: `${formatDateTime(p.at)}: ${value === null ? '—' : fmt(value)}`
			};
		});
	}

	function title(b: api.Binding): string {
		return b.location ?? m['sensors.spoolTitle']({ id: String(b.spool_id) });
	}
	function href(b: api.Binding): string {
		return b.location ? locationHref(b.location) : libraryHref('spool', String(b.spool_id));
	}
</script>

<div class="head">
	<p class="desc">{m['sensors.overview.desc']()}</p>
	{#if list.length}
		<div class="ranges" role="group" aria-label={m['sensors.range.label']()}>
			{#each RANGES as r (r)}
				<button class="range" class:on={hours === r} aria-pressed={hours === r} onclick={() => (hours = r)}
					>{rangeLabel(r)}</button
				>
			{/each}
		</div>
	{/if}
</div>

{#if failed}
	<p class="desc" role="alert">{m['sensors.loadFailed']()}</p>
{:else if !loaded}
	<p class="desc">{m['sensors.loading']()}</p>
{:else if list.length === 0}
	<Card>
		<div class="empty">
			<p>{m['sensors.overview.empty']()}</p>
			{#if admin && onsetup}
				<button class="link" onclick={onsetup}>{m['sensors.overview.setUp']()}</button>
			{/if}
		</div>
	</Card>
{:else}
	<div class="cards">
		{#each list as b (b.id)}
			{@const h = histories[b.id]}
			<Card>
				<div class="card">
					<div class="top">
						<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- the hrefs are built on resolve('/') -->
						<a class="name" href={href(b)}>{title(b)}</a>
						{#if b.too_humid}
							<span class="badge warn">{m['sensors.tooHumid']()}</span>
						{/if}
					</div>
					<div class="values">
						{#if b.humidity}
							<div class="value" class:warn={b.too_humid}>
								<span class="big">{b.last_humidity == null ? '—' : percent(b.last_humidity)}</span>
								<span class="label"
									>{m['sensors.humidity']()} · {m['sensors.limit']({ limit: percent(b.limit) })}</span
								>
							</div>
						{/if}
						{#if b.temperature}
							<div class="value">
								<span class="big">{b.last_temperature == null ? '—' : celsius(b.last_temperature)}</span>
								<span class="label">{m['sensors.temperature']()}</span>
							</div>
						{/if}
					</div>
					<div class="sub">
						{b.last_read
							? m['sensors.lastRead']({ date: formatDateTime(b.last_read) })
							: m['sensors.notReadYet']()}
					</div>
					{#if b.last_error}
						<div class="error">{m['sensors.lastError']({ error: b.last_error })}</div>
					{/if}
					{#if h && h.points.length > 0}
						{#if b.humidity}
							<div class="chart-label">{m['sensors.humidity']()}</div>
							<LineChart
								points={series(h, 'humidity')}
								format={percent}
								threshold={h.limit}
								height={150}
								ariaLabel={m['sensors.chart.humidity']({ name: title(b) })}
							/>
						{/if}
						{#if b.temperature}
							<div class="chart-label">{m['sensors.temperature']()}</div>
							<LineChart
								points={series(h, 'temperature')}
								format={celsius}
								height={150}
								ariaLabel={m['sensors.chart.temperature']({ name: title(b) })}
							/>
						{/if}
					{:else if h}
						<div class="sub">{m['sensors.noHistory']()}</div>
					{/if}
				</div>
			</Card>
		{/each}
	</div>
{/if}

<style>
	.head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		flex-wrap: wrap;
		margin-bottom: 12px;
	}
	.desc {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0;
	}
	.ranges {
		display: flex;
		gap: 4px;
		flex-wrap: wrap;
	}
	.range {
		all: unset;
		cursor: pointer;
		font-size: 12px;
		padding: 3px 9px;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		color: var(--text-muted);
		white-space: nowrap;
	}
	.range.on {
		border-color: var(--accent);
		color: var(--text);
		font-weight: 600;
	}
	.range:focus-visible,
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.cards {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.card {
		padding: 14px 16px;
	}
	.top {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.name {
		font-weight: 600;
		font-size: 14px;
		color: var(--text);
		text-decoration: none;
		overflow-wrap: anywhere;
	}
	.name:hover {
		text-decoration: underline;
	}
	.badge {
		font-size: 11px;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 6px;
		white-space: nowrap;
	}
	.badge.warn {
		color: var(--danger);
		border-color: var(--danger);
	}
	.values {
		display: flex;
		gap: 24px;
		flex-wrap: wrap;
		margin-top: 10px;
	}
	.value {
		display: flex;
		flex-direction: column;
	}
	.big {
		font-size: 22px;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
	}
	.value.warn .big {
		color: var(--danger);
	}
	.label,
	.sub,
	.chart-label {
		font-size: 12px;
		color: var(--text-muted);
	}
	.sub {
		margin-top: 6px;
	}
	.chart-label {
		margin: 12px 0 2px;
	}
	.error {
		font-size: 12px;
		color: var(--danger);
		margin-top: 4px;
		overflow-wrap: anywhere;
	}
	.empty {
		padding: 14px 16px;
		font-size: 13px;
		color: var(--text-muted);
	}
	.empty p {
		margin: 0 0 6px;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
</style>
