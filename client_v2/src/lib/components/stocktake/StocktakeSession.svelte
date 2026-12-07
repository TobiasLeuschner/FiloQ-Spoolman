<script lang="ts">
	import Card from '$components/Card.svelte';
	import Button from '$components/Button.svelte';
	import ConfirmDialog from '$components/ConfirmDialog.svelte';
	import ProgressBar from '$components/ProgressBar.svelte';
	import QrScannerModal from '$components/QrScannerModal.svelte';
	import StocktakeItemRow from './StocktakeItemRow.svelte';
	import StocktakePrint from './StocktakePrint.svelte';
	import {
		cancelStocktake,
		countSpool,
		exportUrl,
		finishStocktake,
		getStocktake,
		uncountItem,
		updateItem,
		type ItemPatch,
		type MissingAction,
		type Stocktake,
		type StocktakeItem
	} from '$lib/api/stocktake';
	import { HttpError, isAbortError } from '$lib/api/http';
	import { scanRelay } from '$lib/api/scanRelay';
	import { scanner } from '$lib/stores/scanner.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { settings } from '$lib/stores/settings.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { nfcSupported, watchTagUids } from '$lib/utils/nfc';
	import { formatDateTime } from '$lib/utils/datetime';
	import { parseCountCode, RecentScans, type CodeInput } from '$lib/stocktake/input';
	import { grams, locationLabel, scopeLabel } from '$lib/stocktake/format';
	import { resolve } from '$app/paths';
	import ScanLine from '@lucide/svelte/icons/scan-line';
	import Nfc from '@lucide/svelte/icons/nfc';
	import Printer from '@lucide/svelte/icons/printer';
	import Download from '@lucide/svelte/icons/download';
	import * as m from '$lib/paraglide/messages';

	let { id }: { id: number } = $props();

	// Counting from several devices at once is the point of keeping the stocktake on
	// the server, so an open one is re-read now and then while the tab is in view.
	const REFRESH_MS = 5000;
	// "Where the database expects it": counting records no location of its own.
	const EXPECTED = '\u0000expected';
	type Filter = 'all' | 'pending' | 'found' | 'issues';

	let stocktake = $state<Stocktake | null>(null);
	let loading = $state(true);
	let failed = $state(false);

	let here = $state(EXPECTED);
	let code = $state('');
	let codeInput = $state<HTMLInputElement | null>(null);
	let weighMode = $state(false);
	let lastItemId = $state<number | null>(null);
	let focusTick = $state(0);
	let filter = $state<Filter>('all');
	let cameraOpen = $state(false);
	let phoneNfc = $state<AbortController | null>(null);

	let missingAction = $state<MissingAction>('keep');
	let moveMisplaced = $state(true);
	let applyWeights = $state(true);
	let confirmFinish = $state(false);
	let confirmCancel = $state(false);
	let busy = $state(false);

	const recent = new RecentScans();

	let open = $derived(stocktake?.status === 'open');
	let editable = $derived(open && auth.canEdit);
	let items = $derived(stocktake?.items ?? []);
	let lastItem = $derived(items.find((i) => i.id === lastItemId) ?? null);

	// The places one can say one is standing at: the stocktake's locations, or, when it
	// covers everything, every location a spool in it was expected in.
	let places = $derived.by(() => {
		if (!stocktake) return [];
		if (stocktake.locations) return stocktake.locations;
		const set: string[] = [];
		for (const item of items) {
			const loc = item.expected_location ?? '';
			if (!set.includes(loc)) set.push(loc);
		}
		return set.sort((a, b) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)));
	});

	let visible = $derived.by(() => {
		switch (filter) {
			case 'pending':
				return items.filter((i) => i.status !== 'found');
			case 'found':
				return items.filter((i) => i.status === 'found');
			case 'issues':
				return items.filter(
					(i) =>
						i.status === 'missing' ||
						i.misplaced ||
						i.weight_deviates ||
						(i.condition !== undefined && i.condition !== 'ok')
				);
			default:
				return items;
		}
	});

	let progress = $derived(
		stocktake && stocktake.summary.expected > 0
			? (100 * (stocktake.summary.expected - stocktake.summary.pending)) / stocktake.summary.expected
			: 0
	);

	$effect(() => {
		const controller = new AbortController();
		const current = id;
		loading = true;
		load(current, controller.signal).then(() => {
			// A stocktake of one location is counted standing at it.
			if (stocktake?.locations?.length === 1) here = stocktake.locations[0];
		});
		return () => controller.abort();
	});

	$effect(() => {
		if (!open) return;
		const current = id;
		const timer = setInterval(() => {
			if (document.visibilityState === 'visible' && !busy) load(current);
		}, REFRESH_MS);
		return () => clearInterval(timer);
	});

	// Taps on the paired NFC reader count, the same way they open a spool elsewhere.
	$effect(() => {
		if (!editable) return;
		return scanRelay.subscribe(scanner.pool, (scan) => {
			if (scan.spool) count({ spool_id: scan.spool.id });
			else if (!scan.filament && recent.fresh(`uid:${scan.uid}`)) {
				toasts.info(m['stocktake.count.unknownTag']({ uid: scan.uid }));
			}
		});
	});

	$effect(() => () => phoneNfc?.abort());

	async function load(current: number, signal?: AbortSignal) {
		try {
			const result = await getStocktake(current, signal);
			if (current !== id) return;
			stocktake = result;
			failed = false;
		} catch (e) {
			if (isAbortError(e, signal)) return;
			console.error('Failed to load the stocktake', e);
			failed = true;
		} finally {
			loading = false;
		}
	}

	function upsert(item: StocktakeItem) {
		if (!stocktake?.items) return;
		const list = stocktake.items;
		stocktake.items = list.some((i) => i.id === item.id)
			? list.map((i) => (i.id === item.id ? item : i))
			: [...list, item];
	}

	async function count(input: CodeInput, grossWeight?: number, fromList = false, condition?: string) {
		if (!editable) return;
		const key = 'spool_id' in input ? `spool:${input.spool_id}` : `uid:${input.tag_uid}`;
		// A list click or a weight is deliberate; a scan may be the same code seen again.
		if (!fromList && grossWeight === undefined && !recent.fresh(key)) return;
		try {
			const item = await countSpool(id, {
				...input,
				location: here === EXPECTED ? undefined : here,
				gross_weight: grossWeight,
				condition
			});
			upsert(item);
			lastItemId = item.id;
			if (weighMode && grossWeight === undefined) focusTick++;
			const spoolId = item.spool_id ?? 0;
			if (item.misplaced) {
				toasts.info(
					m['stocktake.count.countedElsewhere']({
						id: spoolId,
						location: locationLabel(item.expected_location)
					})
				);
			} else if (!fromList) {
				toasts.success(m['stocktake.count.counted']({ id: spoolId }));
			}
			load(id);
		} catch (e) {
			if (e instanceof HttpError && e.status === 404) {
				toasts.error(
					'tag_uid' in input
						? m['stocktake.count.unknownTag']({ uid: input.tag_uid })
						: m['stocktake.count.notFound']()
				);
			} else if (e instanceof HttpError && e.status === 409) {
				load(id);
			} else {
				console.error('Failed to count a spool', e);
				toasts.error(m['stocktake.count.failed']());
			}
		}
	}

	function submitCode(e: SubmitEvent) {
		e.preventDefault();
		const parsed = parseCountCode(code);
		if (!parsed) {
			toasts.error(m['stocktake.count.unknownCode']());
			return;
		}
		code = '';
		// A typed code is deliberate even when repeated, unlike a camera frame.
		count(parsed, undefined, true);
		codeInput?.focus();
	}

	async function patch(item: StocktakeItem, change: ItemPatch) {
		try {
			upsert(await updateItem(id, item.id, change));
			load(id);
		} catch (e) {
			console.error('Failed to update a stocktake item', e);
			toasts.error(m['stocktake.item.saveFailed']());
			load(id);
		}
	}

	async function undo(item: StocktakeItem) {
		try {
			await uncountItem(id, item.id);
			if (lastItemId === item.id) lastItemId = null;
			await load(id);
		} catch (e) {
			console.error('Failed to undo a count', e);
			toasts.error(m['stocktake.item.saveFailed']());
		}
	}

	function togglePhoneNfc() {
		if (phoneNfc) {
			phoneNfc.abort();
			phoneNfc = null;
			return;
		}
		const ac = new AbortController();
		phoneNfc = ac;
		watchTagUids(
			ac.signal,
			(uid) => count({ tag_uid: uid }),
			(err) => {
				if (ac.signal.aborted) return;
				console.error('Phone NFC stopped', err);
				toasts.error(m['tags.nfc.unknown']());
				phoneNfc = null;
			}
		);
	}

	async function finish() {
		busy = true;
		try {
			stocktake = await finishStocktake(id, {
				missing_action: missingAction,
				move_misplaced: moveMisplaced,
				apply_weights: applyWeights
			});
			confirmFinish = false;
			filter = 'issues';
			toasts.success(m['stocktake.finish.done']());
		} catch (e) {
			console.error('Failed to finish the stocktake', e);
			toasts.error(m['stocktake.finish.failed']());
		} finally {
			busy = false;
		}
	}

	async function cancel() {
		busy = true;
		try {
			stocktake = await cancelStocktake(id);
			confirmCancel = false;
			toasts.success(m['stocktake.cancelled']());
		} catch (e) {
			console.error('Failed to cancel the stocktake', e);
			toasts.error(m['stocktake.cancelFailed']());
		} finally {
			busy = false;
		}
	}

	function filterCount(f: Filter): number {
		if (!stocktake) return 0;
		const s = stocktake.summary;
		switch (f) {
			case 'pending':
				return s.pending + s.missing;
			case 'found':
				return items.filter((i) => i.status === 'found').length;
			case 'issues':
				return items.filter(
					(i) =>
						i.status === 'missing' ||
						i.misplaced ||
						i.weight_deviates ||
						(i.condition !== undefined && i.condition !== 'ok')
				).length;
			default:
				return items.length;
		}
	}
</script>

<div class="no-print">
	<a class="back" href={resolve('/stocktake')}>← {m['stocktake.back']()}</a>
</div>

{#if loading && !stocktake}
	<p class="dim">{m['auth.loading']()}…</p>
{:else if failed && !stocktake}
	<p class="notice">{m['stocktake.loadFailed']()}</p>
{:else if stocktake}
	<div class="print-only"><StocktakePrint {stocktake} /></div>
	<div class="screen">
		<header class="head">
			<div>
				<h1>
					{m['stocktake.header']()}: {scopeLabel(stocktake.locations)}
					<span class="badge {stocktake.status}">{m[`stocktake.status.${stocktake.status}`]()}</span>
				</h1>
				<div class="dim small">
					{stocktake.created_by
						? m['stocktake.startedBy']({
								date: formatDateTime(stocktake.created),
								user: stocktake.created_by
							})
						: m['stocktake.started']({ date: formatDateTime(stocktake.created) })}
					{#if stocktake.finished && stocktake.status === 'finished'}
						·
						{stocktake.finished_by
							? m['stocktake.finishedBy']({
									date: formatDateTime(stocktake.finished),
									user: stocktake.finished_by
								})
							: m['stocktake.finishedOn']({ date: formatDateTime(stocktake.finished) })}
					{/if}
					· ±{stocktake.weight_tolerance} g
				</div>
				{#if stocktake.comment}<div class="comment">{stocktake.comment}</div>{/if}
			</div>
			<div class="head-actions no-print">
				<Button variant="outline" href={exportUrl(stocktake.id)}>
					<Download size={14} />
					{m['stocktake.report.csv']()}
				</Button>
				<Button variant="outline" onclick={() => window.print()}>
					<Printer size={14} />
					{open ? m['stocktake.print.buttonChecklist']() : m['stocktake.print.buttonReport']()}
				</Button>
			</div>
		</header>

		<div class="progress">
			<ProgressBar value={progress} width="100%" height={6} />
			<span class="dim small">
				{m['stocktake.progress']({
					found: stocktake.summary.found,
					expected: stocktake.summary.expected
				})}
			</span>
		</div>

		<div class="stats">
			{#each [['expected', stocktake.summary.expected], ['found', stocktake.summary.found], [stocktake.status === 'open' ? 'pending' : 'missing', stocktake.status === 'open' ? stocktake.summary.pending : stocktake.summary.missing], ['misplaced', stocktake.summary.misplaced], ['unexpected', stocktake.summary.unexpected], ['deviations', stocktake.summary.weight_deviations]] as [key, value] (key)}
				<div class="stat">
					<div class="stat-value">{value}</div>
					<div class="stat-label">{m[`stocktake.summary.${key}` as 'stocktake.summary.found']()}</div>
				</div>
			{/each}
			<div class="stat">
				<div class="stat-value">{grams(stocktake.summary.found_weight)}</div>
				<div class="stat-label">
					{m['stocktake.summary.foundWeight']()} / {grams(stocktake.summary.expected_weight)}
				</div>
			</div>
			{#if stocktake.summary.expected_value > 0}
				<div class="stat">
					<div class="stat-value">{settings.formatPrice(stocktake.summary.found_value)}</div>
					<div class="stat-label">
						{m['stocktake.summary.foundValue']()} / {settings.formatPrice(stocktake.summary.expected_value)}
					</div>
				</div>
			{/if}
		</div>

		{#if open && !auth.canEdit}
			<p class="notice">{m['stocktake.readOnly']()}</p>
		{/if}

		{#if editable}
			<section class="no-print">
				<Card>
					<div class="count">
						<div class="count-row">
							<label class="field">
								<span class="label">{m['stocktake.count.here']()}</span>
								<select class="sel" bind:value={here}>
									<option value={EXPECTED}>{m['stocktake.count.hereExpected']()}</option>
									{#each places as place (place)}
										<option value={place}>{locationLabel(place)}</option>
									{/each}
								</select>
							</label>
							<form class="field grow" onsubmit={submitCode}>
								<span class="label">{m['stocktake.count.code']()}</span>
								<span class="code-row">
									<input
										bind:this={codeInput}
										class="text"
										type="text"
										autocomplete="off"
										autocapitalize="off"
										spellcheck="false"
										bind:value={code}
										placeholder={m['stocktake.count.codePlaceholder']()}
										aria-label={m['stocktake.count.code']()}
									/>
									<Button type="submit" disabled={!code.trim()}>{m['stocktake.count.add']()}</Button>
								</span>
							</form>
						</div>
						<p class="desc">{m['stocktake.count.hereDesc']()}</p>
						<div class="count-row">
							<Button variant="outline" onclick={() => (cameraOpen = true)}>
								<ScanLine size={14} />
								{m['stocktake.count.camera']()}
							</Button>
							{#if nfcSupported()}
								<Button variant={phoneNfc ? 'primary' : 'outline'} onclick={togglePhoneNfc}>
									<Nfc size={14} />
									{phoneNfc ? m['stocktake.count.phoneNfcActive']() : m['stocktake.count.phoneNfc']()}
								</Button>
							{/if}
							<label class="inline" title={m['stocktake.count.weighDesc']()}>
								<input type="checkbox" bind:checked={weighMode} />
								<span>{m['stocktake.count.weigh']()}</span>
							</label>
							<span class="dim small">{m['stocktake.count.relay']()}</span>
						</div>
					</div>
					{#if lastItem}
						<div class="last">
							<div class="label">{m['stocktake.count.last']()}</div>
							{#key focusTick}
								<StocktakeItemRow
									item={lastItem}
									editable
									focusWeight={weighMode && focusTick > 0}
									oncount={(item, gross, condition) =>
										count({ spool_id: item.spool_id ?? 0 }, gross, true, condition)}
									onpatch={patch}
									onundo={undo}
								/>
							{/key}
						</div>
					{/if}
				</Card>
			</section>
		{/if}

		<section>
			<div class="filters no-print" role="tablist">
				{#each ['all', 'pending', 'found', 'issues'] as const as f (f)}
					<button
						class="tab"
						class:active={filter === f}
						role="tab"
						aria-selected={filter === f}
						onclick={() => (filter = f)}
					>
						{m[`stocktake.filter.${f}`]()} <span class="dim">{filterCount(f)}</span>
					</button>
				{/each}
			</div>
			<Card divided>
				{#each visible as item (item.id)}
					<StocktakeItemRow
						{item}
						{editable}
						oncount={(it, gross, condition) => count({ spool_id: it.spool_id ?? 0 }, gross, true, condition)}
						onpatch={patch}
						onundo={undo}
					/>
				{:else}
					<div class="empty">{m['stocktake.filter.empty']()}</div>
				{/each}
			</Card>
		</section>

		{#if editable}
			<section class="no-print">
				<h2>{m['stocktake.finish.title']()}</h2>
				<p class="desc">{m['stocktake.finish.desc']()}</p>
				<Card divided>
					<div class="setting">
						<span class="setting-label">{m['stocktake.finish.missingAction']()}</span>
						<select class="sel" bind:value={missingAction}>
							<option value="keep">{m['stocktake.action.keep']()}</option>
							<option value="archive">{m['stocktake.action.archive']()}</option>
							<option value="clear_location">{m['stocktake.action.clear_location']()}</option>
						</select>
					</div>
					<label class="setting">
						<span>
							<span class="setting-label">{m['stocktake.finish.moveMisplaced']()}</span>
							<span class="desc block">{m['stocktake.finish.moveMisplacedDesc']()}</span>
						</span>
						<input type="checkbox" class="box" bind:checked={moveMisplaced} />
					</label>
					<label class="setting">
						<span>
							<span class="setting-label">{m['stocktake.finish.applyWeights']()}</span>
							<span class="desc block">{m['stocktake.finish.applyWeightsDesc']()}</span>
						</span>
						<input type="checkbox" class="box" bind:checked={applyWeights} />
					</label>
					<div class="setting actions">
						<Button variant="danger-ghost" disabled={busy} onclick={() => (confirmCancel = true)}>
							{m['stocktake.cancel']()}
						</Button>
						<Button disabled={busy} onclick={() => (confirmFinish = true)}
							>{m['stocktake.finish.button']()}</Button
						>
					</div>
				</Card>
			</section>
		{/if}
	</div>

	<QrScannerModal
		open={cameraOpen}
		onclose={() => (cameraOpen = false)}
		ondecode={(ref) => {
			if (ref.kind === 'spool') count({ spool_id: ref.id });
		}}
	/>

	<ConfirmDialog
		open={confirmFinish}
		title={m['stocktake.finish.confirmTitle']()}
		lines={[
			...(stocktake.summary.pending > 0
				? [m['stocktake.finish.confirmPending']({ count: stocktake.summary.pending })]
				: []),
			m['stocktake.finish.confirmApply']()
		]}
		confirmLabel={m['stocktake.finish.button']()}
		onconfirm={finish}
		onclose={() => (confirmFinish = false)}
		{busy}
	/>
	<ConfirmDialog
		open={confirmCancel}
		title={m['stocktake.cancelTitle']()}
		lines={[m['stocktake.cancelBody']()]}
		confirmLabel={m['stocktake.cancel']()}
		onconfirm={cancel}
		onclose={() => (confirmCancel = false)}
		{busy}
	/>
{/if}

<style>
	.back {
		font-size: 12px;
		color: var(--text-dim);
		text-decoration: none;
	}
	.back:hover {
		color: var(--accent);
	}
	.head {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 16px;
		margin-top: 10px;
	}
	h1 {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		margin: 0;
		font-size: 16px;
		font-weight: 700;
	}
	h2 {
		margin: 0;
		font-size: 14px;
		font-weight: 700;
	}
	.head-actions {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
		justify-content: flex-end;
	}
	.comment {
		margin-top: 4px;
		font-size: 12.5px;
	}
	section {
		margin-top: 18px;
	}
	.dim {
		color: var(--text-dim);
	}
	.small {
		font-size: 11.5px;
	}
	.desc {
		margin: 3px 0 10px;
		font-size: 12px;
		color: var(--text-dim);
	}
	.desc.block {
		display: block;
		margin: 2px 0 0;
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
	.badge {
		padding: 1px 7px;
		border-radius: 999px;
		font-size: 10.5px;
		font-weight: 600;
		background: var(--surface-sunken);
		color: var(--text-2);
		border: 1px solid var(--border);
	}
	.badge.open {
		color: var(--accent);
		border-color: color-mix(in srgb, var(--accent) 40%, transparent);
	}
	.badge.cancelled {
		color: var(--danger);
	}

	.progress {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-top: 14px;
	}
	.stats {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
		gap: 8px;
		margin-top: 12px;
	}
	.stat {
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface);
	}
	.stat-value {
		font-size: 16px;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
	}
	.stat-label {
		font-size: 11px;
		color: var(--text-dim);
	}

	.count {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 14px;
	}
	.count .desc {
		margin: 0;
	}
	.count-row {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: 12px;
	}
	.count-row:last-child {
		align-items: center;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin: 0;
	}
	.field.grow {
		flex: 1;
		min-width: 240px;
	}
	.label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.code-row {
		display: flex;
		gap: 8px;
	}
	.code-row .text {
		flex: 1;
		min-width: 0;
	}
	.text,
	.sel {
		height: 44px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 13px;
		outline: none;
	}
	.text:focus,
	.sel:focus {
		border-color: var(--accent);
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: 12.5px;
		min-height: 44px;
	}
	.inline input,
	.box {
		width: 18px;
		height: 18px;
		flex: none;
		accent-color: var(--accent);
	}
	.last {
		border-top: 1px solid var(--border-soft);
		padding-top: 8px;
	}
	.last .label {
		padding: 0 14px;
	}

	.filters {
		display: flex;
		gap: 4px;
		margin-bottom: 8px;
		flex-wrap: wrap;
	}
	.tab {
		min-height: 36px;
		padding: 0 12px;
		border: 1px solid var(--border);
		border-radius: 999px;
		background: var(--surface);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		cursor: pointer;
	}
	.tab.active {
		border-color: var(--accent-border);
		background: var(--accent-wash);
		color: var(--accent);
		font-weight: 600;
	}
	.empty {
		padding: 16px;
		font-size: 12.5px;
		color: var(--text-dim);
	}

	.setting {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 16px;
		padding: 12px 14px;
		cursor: default;
	}
	label.setting {
		cursor: pointer;
	}
	.setting-label {
		font-size: 13px;
		font-weight: 600;
	}
	.setting.actions {
		justify-content: flex-end;
	}

	@media (max-width: 640px) {
		.head {
			flex-direction: column;
		}
		.head-actions {
			justify-content: flex-start;
		}
		/* 16px keeps iOS from zooming into the field. */
		.text,
		.sel {
			font-size: 16px;
		}
	}

	.print-only {
		display: none;
	}
	@media print {
		.screen {
			display: none !important;
		}
		.print-only {
			display: block;
		}
		:global(body),
		:global(.app),
		:global(main),
		:global(.page) {
			background: #fff !important;
		}
		.no-print,
		:global(.topbar),
		:global(.footer) {
			display: none !important;
		}
		:global(.scroll-y),
		:global(main),
		:global(.app) {
			overflow: visible !important;
			height: auto !important;
		}
		.stat {
			break-inside: avoid;
		}
	}
</style>
