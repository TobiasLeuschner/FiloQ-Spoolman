<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Links and goto() here take stocktakeHref(), which already resolves against the
	   deploy base path and appends the ?id= query the rule cannot see through. */
	import Card from '$components/Card.svelte';
	import Button from '$components/Button.svelte';
	import ConfirmDialog from '$components/ConfirmDialog.svelte';
	import {
		deleteStocktake,
		listDue,
		listStocktakes,
		startStocktake,
		type LocationDue,
		type Stocktake
	} from '$lib/api/stocktake';
	import { getSettings, parseSetting, setSetting } from '$lib/api/settings';
	import { isAbortError } from '$lib/api/http';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { trackSave } from '$lib/utils/autosave';
	import { formatDateTime, formatShortDate } from '$lib/utils/datetime';
	import { locationLabel, scopeLabel, stocktakeHref } from '$lib/stocktake/format';
	import { goto } from '$app/navigation';
	import * as m from '$lib/paraglide/messages';

	let due = $state<LocationDue[]>([]);
	let history = $state<Stocktake[]>([]);
	let loading = $state(true);
	let failed = $state(false);

	// Settings, read here rather than through the settings store: nothing else in the
	// app needs them.
	let defaultInterval = $state(0);
	let defaultTolerance = $state(20);
	let overrides = $state<Record<string, number>>({});

	// The new-stocktake form.
	let all = $state(false);
	let picked = $state<string[]>([]);
	let comment = $state('');
	let tolerance = $state<number | null>(null);
	let starting = $state(false);

	let deleting = $state<Stocktake | null>(null);
	let deleteBusy = $state(false);

	$effect(() => {
		const controller = new AbortController();
		load(controller.signal);
		return () => controller.abort();
	});

	async function load(signal?: AbortSignal) {
		try {
			const [d, h, s] = await Promise.all([
				listDue(signal),
				listStocktakes(undefined, signal),
				getSettings(signal)
			]);
			due = d;
			history = h;
			defaultInterval = parseSetting(s.stocktake_interval_days, 0);
			defaultTolerance = parseSetting(s.stocktake_weight_tolerance, 20);
			overrides = parseSetting(s.stocktake_location_intervals, {});
			failed = false;
		} catch (e) {
			if (isAbortError(e, signal)) return;
			console.error('Failed to load stocktakes', e);
			failed = true;
		} finally {
			loading = false;
		}
	}

	async function start(locations: string[] | null) {
		if (locations !== null && locations.length === 0) {
			toasts.error(m['stocktake.new.pickOne']());
			return;
		}
		starting = true;
		try {
			const created = await startStocktake({
				locations,
				comment: comment.trim() || undefined,
				weight_tolerance: tolerance ?? undefined
			});
			await goto(stocktakeHref(created.id));
		} catch (e) {
			console.error('Failed to start a stocktake', e);
			toasts.error(m['stocktake.new.failed']());
		} finally {
			starting = false;
		}
	}

	function togglePicked(location: string, on: boolean) {
		picked = on ? [...picked, location] : picked.filter((l) => l !== location);
	}

	function wholeNumber(value: string): number | null {
		if (value.trim() === '') return null;
		const n = Math.floor(Number(value));
		return Number.isFinite(n) && n >= 0 ? n : null;
	}

	async function saveDefaultInterval(value: string) {
		const days = wholeNumber(value);
		if (days === null) return;
		defaultInterval = days;
		await trackSave(setSetting('stocktake_interval_days', days));
		await load();
	}

	function saveTolerance(value: string) {
		const grams = Number(value);
		if (!Number.isFinite(grams) || grams < 0) return;
		defaultTolerance = grams;
		trackSave(setSetting('stocktake_weight_tolerance', grams));
	}

	async function saveOverride(location: string, value: string) {
		const days = wholeNumber(value);
		const next = { ...overrides };
		if (days === null) delete next[location];
		else next[location] = days;
		overrides = next;
		await trackSave(setSetting('stocktake_location_intervals', next));
		await load();
	}

	async function confirmDelete() {
		if (!deleting) return;
		deleteBusy = true;
		try {
			await deleteStocktake(deleting.id);
			toasts.success(m['stocktake.deleted']());
			deleting = null;
			await load();
		} catch (e) {
			console.error('Failed to delete a stocktake', e);
			toasts.error(m['stocktake.deleteFailed']());
		} finally {
			deleteBusy = false;
		}
	}
</script>

{#if loading}
	<p class="dim">{m['auth.loading']()}…</p>
{:else if failed}
	<p class="notice">{m['stocktake.loadFailed']()}</p>
{:else}
	{#if !auth.canEdit}
		<p class="notice">{m['stocktake.readOnly']()}</p>
	{/if}

	<section>
		<h2>{m['stocktake.due.title']()}</h2>
		<p class="desc">{m['stocktake.due.desc']()}</p>
		<Card divided>
			{#if due.length === 0}
				<div class="empty">{m['stocktake.due.empty']()}</div>
			{:else}
				<div class="row head" aria-hidden="true">
					<span class="c-loc">{m['stocktake.due.location']()}</span>
					<span class="c-num">{m['stocktake.due.spools']()}</span>
					<span class="c-date">{m['stocktake.due.last']()}</span>
					<span class="c-date">{m['stocktake.due.next']()}</span>
					<span class="c-int">{m['stocktake.due.interval']()}</span>
					<span class="c-act"></span>
				</div>
				{#each due as row (row.location)}
					<div class="row">
						<span class="c-loc">
							{#if auth.canEdit && row.open_stocktake_id === null}
								<input
									type="checkbox"
									class="pick"
									checked={picked.includes(row.location)}
									disabled={all}
									aria-label={locationLabel(row.location)}
									onchange={(e) => togglePicked(row.location, e.currentTarget.checked)}
								/>
							{/if}
							<span class="loc-name">{locationLabel(row.location)}</span>
							{#if row.open_stocktake_id !== null}
								<span class="badge open">{m['stocktake.due.inProgress']()}</span>
							{:else if row.due}
								<span class="badge due">{m['stocktake.due.isDue']()}</span>
							{:else if row.interval_days > 0}
								<span class="badge ok">{m['stocktake.due.ok']()}</span>
							{/if}
						</span>
						<span class="c-num">{row.spool_count}</span>
						<span class="c-date">
							<span class="m-label">{m['stocktake.due.last']()}:</span>
							{row.last_stocktake ? formatShortDate(row.last_stocktake) : m['stocktake.due.never']()}
						</span>
						<span class="c-date">
							<span class="m-label">{m['stocktake.due.next']()}:</span>
							{#if row.interval_days === 0}
								<span class="dim">{m['stocktake.due.off']()}</span>
							{:else if row.next_due}
								{formatShortDate(row.next_due)}
							{:else}
								—
							{/if}
						</span>
						<span class="c-int">
							<span class="m-label">{m['stocktake.due.interval']()}:</span>
							{#if auth.canManage}
								<input
									class="num"
									type="number"
									min="0"
									value={overrides[row.location] ?? ''}
									placeholder={m['stocktake.due.intervalDefault']()}
									aria-label={`${m['stocktake.due.interval']()} ${locationLabel(row.location)}`}
									onchange={(e) => saveOverride(row.location, e.currentTarget.value)}
								/>
							{:else}
								{row.interval_days || '—'}
							{/if}
						</span>
						<span class="c-act">
							{#if row.open_stocktake_id !== null}
								<Button variant="outline" href={stocktakeHref(row.open_stocktake_id)}>
									{m['stocktake.due.continue']()}
								</Button>
							{:else if auth.canEdit}
								<Button variant="ghost" disabled={starting} onclick={() => start([row.location])}>
									{m['stocktake.due.count']()}
								</Button>
							{/if}
						</span>
					</div>
				{/each}
			{/if}
		</Card>
	</section>

	{#if auth.canEdit}
		<section>
			<h2>{m['stocktake.new.title']()}</h2>
			<p class="desc">{m['stocktake.new.desc']()}</p>
			<Card>
				<div class="form">
					<label class="inline">
						<input type="checkbox" bind:checked={all} />
						<span>{m['stocktake.new.all']()}</span>
					</label>
					{#if !all}
						<div class="chips">
							{#each picked as location (location)}
								<span class="chip">{locationLabel(location)}</span>
							{:else}
								<span class="dim">{m['stocktake.new.pickOne']()}</span>
							{/each}
						</div>
					{/if}
					<div class="fields">
						<label class="field grow">
							<span class="label">{m['stocktake.new.comment']()}</span>
							<input
								class="text"
								type="text"
								maxlength="1024"
								bind:value={comment}
								placeholder={m['stocktake.new.commentPlaceholder']()}
							/>
						</label>
						<label class="field">
							<span class="label">{m['stocktake.new.tolerance']()}</span>
							<span class="with-unit">
								<input
									class="num"
									type="number"
									min="0"
									bind:value={tolerance}
									placeholder={String(defaultTolerance)}
								/>
								<span class="unit">{m['stocktake.settings.grams']()}</span>
							</span>
						</label>
					</div>
					<div>
						<Button
							disabled={starting || (!all && picked.length === 0)}
							onclick={() => start(all ? null : picked)}
						>
							{starting ? m['stocktake.new.starting']() : m['stocktake.new.start']()}
						</Button>
					</div>
				</div>
			</Card>
		</section>
	{/if}

	{#if auth.canManage}
		<section>
			<h2>{m['stocktake.settings.title']()}</h2>
			<Card divided>
				<div class="setting">
					<div>
						<div class="setting-label">{m['stocktake.settings.interval']()}</div>
						<div class="desc">{m['stocktake.settings.intervalDesc']()}</div>
					</div>
					<span class="with-unit">
						<input
							class="num"
							type="number"
							min="0"
							value={defaultInterval}
							aria-label={m['stocktake.settings.interval']()}
							onchange={(e) => saveDefaultInterval(e.currentTarget.value)}
						/>
						<span class="unit">{m['stocktake.settings.days']()}</span>
					</span>
				</div>
				<div class="setting">
					<div>
						<div class="setting-label">{m['stocktake.settings.tolerance']()}</div>
						<div class="desc">{m['stocktake.settings.toleranceDesc']()}</div>
					</div>
					<span class="with-unit">
						<input
							class="num"
							type="number"
							min="0"
							value={defaultTolerance}
							aria-label={m['stocktake.settings.tolerance']()}
							onchange={(e) => saveTolerance(e.currentTarget.value)}
						/>
						<span class="unit">{m['stocktake.settings.grams']()}</span>
					</span>
				</div>
			</Card>
		</section>
	{/if}

	<section>
		<h2>{m['stocktake.history.title']()}</h2>
		<Card divided>
			{#if history.length === 0}
				<div class="empty">{m['stocktake.history.empty']()}</div>
			{:else}
				{#each history as item (item.id)}
					<div class="hist">
						<a class="hist-main" href={stocktakeHref(item.id)}>
							<span class="hist-title">
								{scopeLabel(item.locations)}
								<span class="badge {item.status}">{m[`stocktake.status.${item.status}`]()}</span>
							</span>
							<span class="dim small">
								{formatDateTime(item.created)}
								· {m['stocktake.history.counted']({
									found: item.summary.found,
									expected: item.summary.expected
								})}
								{#if item.summary.missing}· {m['stocktake.summary.missing']()}: {item.summary.missing}{/if}
								{#if item.summary.misplaced}· {m['stocktake.summary.misplaced']()}: {item.summary
										.misplaced}{/if}
								{#if item.comment}· {item.comment}{/if}
							</span>
						</a>
						{#if auth.canManage}
							<Button variant="danger-ghost" onclick={() => (deleting = item)}
								>{m['stocktake.delete']()}</Button
							>
						{/if}
					</div>
				{/each}
			{/if}
		</Card>
	</section>
{/if}

<ConfirmDialog
	open={deleting !== null}
	title={m['stocktake.deleteTitle']()}
	lines={[m['stocktake.deleteBody']()]}
	confirmLabel={m['stocktake.delete']()}
	onconfirm={confirmDelete}
	onclose={() => (deleting = null)}
	busy={deleteBusy}
/>

<style>
	section {
		margin-top: 22px;
	}
	h2 {
		margin: 0;
		font-size: 14px;
		font-weight: 700;
	}
	.desc {
		margin: 3px 0 10px;
		font-size: 12px;
		color: var(--text-dim);
	}
	.setting .desc {
		margin: 2px 0 0;
		font-size: 11.5px;
	}
	.dim {
		color: var(--text-dim);
	}
	.small {
		font-size: 11.5px;
	}
	.notice {
		margin: 12px 0 0;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
		background: var(--surface-sunken);
		color: var(--text-2);
		font-size: 0.82rem;
	}
	.empty {
		padding: 16px;
		font-size: 12.5px;
		color: var(--text-dim);
	}

	.row {
		display: grid;
		grid-template-columns: minmax(160px, 1fr) 60px 110px 120px 96px 110px;
		gap: 10px;
		align-items: center;
		padding: 8px 14px;
		font-size: 12.5px;
	}
	.row.head {
		font-size: 11px;
		color: var(--text-dim);
		padding-top: 10px;
		padding-bottom: 6px;
	}
	.c-loc {
		display: flex;
		align-items: center;
		gap: 8px;
		min-width: 0;
	}
	.loc-name {
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.c-num {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	.c-act {
		display: flex;
		justify-content: flex-end;
	}
	.m-label {
		display: none;
	}
	.pick {
		width: 18px;
		height: 18px;
		flex: none;
		accent-color: var(--accent);
	}

	.badge {
		flex: none;
		padding: 1px 7px;
		border-radius: 999px;
		font-size: 10.5px;
		font-weight: 600;
		background: var(--surface-sunken);
		color: var(--text-2);
		border: 1px solid var(--border);
	}
	.badge.due,
	.badge.cancelled {
		color: var(--danger);
		border-color: color-mix(in srgb, var(--danger) 40%, transparent);
	}
	.badge.open {
		color: var(--accent);
		border-color: color-mix(in srgb, var(--accent) 40%, transparent);
	}
	.badge.ok,
	.badge.finished {
		color: var(--text-2);
	}

	.form {
		display: flex;
		flex-direction: column;
		gap: 12px;
		padding: 14px;
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 13px;
		min-height: 32px;
	}
	.inline input {
		width: 18px;
		height: 18px;
		accent-color: var(--accent);
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		font-size: 12px;
	}
	.chip {
		padding: 3px 9px;
		border-radius: 999px;
		background: var(--surface-sunken);
		border: 1px solid var(--border);
	}
	.fields {
		display: flex;
		flex-wrap: wrap;
		gap: 14px;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.field.grow {
		flex: 1;
		min-width: 220px;
	}
	.label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.with-unit {
		display: inline-flex;
		align-items: center;
		gap: 6px;
	}
	.unit {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.text,
	.num {
		height: 44px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		outline: none;
	}
	.num {
		width: 86px;
		text-align: right;
	}
	.row .num {
		height: 34px;
		width: 86px;
	}
	.text:focus,
	.num:focus {
		border-color: var(--accent);
	}

	.setting {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 16px;
		padding: 12px 14px;
	}
	.setting-label {
		font-size: 13px;
		font-weight: 600;
	}

	.hist {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 10px 14px;
	}
	.hist-main {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
		color: inherit;
		text-decoration: none;
	}
	.hist-main:hover .hist-title {
		color: var(--accent);
	}
	.hist-title {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 13px;
		font-weight: 600;
	}

	@media (max-width: 760px) {
		.row {
			grid-template-columns: 1fr auto;
		}
		.row.head {
			display: none;
		}
		.row .c-date,
		.row .c-int {
			grid-column: 1 / -1;
			font-size: 11.5px;
			color: var(--text-dim);
		}
		.row .c-num {
			text-align: right;
		}
		.m-label {
			display: inline;
			margin-right: 4px;
		}
		.row .c-act {
			grid-column: 1 / -1;
			justify-content: flex-start;
		}
	}
</style>
