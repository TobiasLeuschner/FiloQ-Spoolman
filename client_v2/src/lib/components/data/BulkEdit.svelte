<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Export hrefs are API URLs; the labels href is built with resolve() below. */
	// Change many spools at once. Spools are picked from a filtered list, the change is
	// previewed on the server (a dry run listing every field that would change), and only
	// then written, all or nothing. IDs, NFC tags and QR codes are never touched.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import Checkbox from '../Checkbox.svelte';
	import Pagination from '../Pagination.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import * as api from '$lib/api/dataTransfer';
	import { getJson, getList, HttpError, isAbortError } from '$lib/api/http';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { weightAuto } from '$lib/utils/format';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';

	type RawSpool = {
		id: number;
		location?: string | null;
		remaining_weight?: number | null;
		archived?: boolean;
		lot_nr?: string | null;
		filament: {
			id: number;
			name?: string | null;
			material?: string | null;
			vendor?: { name?: string } | null;
		};
	};

	// --- filters and listing ------------------------------------------------------------

	let name = $state('');
	let material = $state('');
	let location = $state('');
	let archived = $state(false);
	let page = $state(1);
	let pageSize = $state(50);
	let rows = $state<RawSpool[]>([]);
	let total = $state(0);
	let loading = $state(true);
	let reload = $state(0);
	let materials = $state<string[]>([]);
	let locations = $state<string[]>([]);
	let filaments = $state<{ id: number; label: string }[]>([]);

	let query = $derived({
		'filament.name': name.trim() || undefined,
		'filament.material': material || undefined,
		location: location || undefined,
		allow_archived: archived ? 'true' : undefined
	});

	$effect(() => {
		const ctl = new AbortController();
		Promise.all([
			getJson<string[]>('/material', {}, ctl.signal),
			getJson<string[]>('/location', {}, ctl.signal),
			getList('/filament', { sort: 'vendor.name:asc,name:asc' }, ctl.signal)
		])
			.then(([mat, loc, fil]) => {
				materials = mat.filter(Boolean);
				locations = loc.filter(Boolean);
				filaments = (fil.items as RawSpool['filament'][]).map((f) => ({
					id: f.id,
					label: [f.vendor?.name, f.name, f.material].filter(Boolean).join(' · ')
				}));
			})
			.catch(() => {});
		return () => ctl.abort();
	});

	$effect(() => {
		void reload;
		const q = query;
		const offset = (page - 1) * pageSize;
		const limit = pageSize;
		const ctl = new AbortController();
		loading = true;
		getList('/spool', { ...q, limit, offset, sort: 'id:asc' }, ctl.signal)
			.then((res) => {
				rows = res.items as RawSpool[];
				total = res.total;
				loading = false;
			})
			.catch((e) => {
				if (!isAbortError(e, ctl.signal)) loading = false;
			});
		return () => ctl.abort();
	});

	// --- selection ---------------------------------------------------------------------
	// Kept across pages and filter changes, so a selection can be built up in steps.

	let selected = $state<number[]>([]);
	let selectedSet = $derived(new Set(selected));
	let allOnPage = $derived(rows.length > 0 && rows.every((r) => selectedSet.has(r.id)));

	function toggle(id: number, on: boolean) {
		selected = on ? [...selected, id] : selected.filter((x) => x !== id);
	}
	function togglePage(on: boolean) {
		const ids = rows.map((r) => r.id);
		selected = on ? [...new Set([...selected, ...ids])] : selected.filter((x) => !ids.includes(x));
	}
	async function selectAllMatching() {
		const res = await getList('/spool', { ...query, limit: 5000, offset: 0 });
		selected = [...new Set([...selected, ...(res.items as RawSpool[]).map((r) => r.id)])];
	}

	// --- the change ------------------------------------------------------------------------

	let action = $state<api.SpoolAction>('update');
	// Each field has an "apply" switch: a field left off is not touched, one switched on with
	// an empty value clears it.
	let apply = $state({
		location: false,
		filament_id: false,
		price: false,
		lot_nr: false,
		comment: false,
		extra: false
	});
	let values = $state({
		location: '',
		filament_id: '',
		price: '',
		lot_nr: '',
		comment: '',
		extraKey: '',
		extraValue: ''
	});
	let result = $state<api.BulkResult | null>(null);
	let busy = $state(false);
	let confirming = $state(false);

	function data(): api.SpoolBulkData | null {
		if (action !== 'update') return null;
		const out: api.SpoolBulkData = {};
		if (apply.location) out.location = values.location.trim() || null;
		if (apply.filament_id) out.filament_id = values.filament_id ? Number(values.filament_id) : null;
		if (apply.price) out.price = values.price === '' ? null : Number(String(values.price).replace(',', '.'));
		if (apply.lot_nr) out.lot_nr = values.lot_nr.trim() || null;
		if (apply.comment) out.comment = values.comment.trim() || null;
		if (apply.extra && values.extraKey.trim()) {
			// Extra field values are JSON text on the wire, like everywhere else in the API.
			out.extra = {
				[values.extraKey.trim()]: values.extraValue === '' ? null : JSON.stringify(values.extraValue)
			};
		}
		return out;
	}

	async function send(dryRun: boolean) {
		busy = true;
		try {
			result = await api.bulkSpools(selected, action, data(), dryRun);
			if (!dryRun) {
				toasts.success(m['data.bulk.done']({ count: result.changed }));
				reload++;
				if (action === 'delete') selected = [];
			}
		} catch (e) {
			if (e instanceof HttpError && e.status === 409 && e.body && 'items' in e.body) {
				result = e.body as unknown as api.BulkResult;
			} else toasts.error(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
			confirming = false;
		}
	}

	// Anything changed since the preview makes it stale.
	$effect(() => {
		void action;
		void JSON.stringify(apply);
		void JSON.stringify(values);
		void selected.length;
		result = null;
	});

	let canRun = $derived(
		result !== null &&
			result.dry_run &&
			result.failed.length === 0 &&
			result.missing.length === 0 &&
			result.changed > 0
	);

	const ACTIONS: api.SpoolAction[] = ['update', 'archive', 'unarchive', 'delete'];
	const messages = m as unknown as Record<string, ((p?: Record<string, unknown>) => string) | undefined>;
	const actionName = (a: string) => messages[`data.bulk.action.${a}`]?.() ?? a;

	function show(v: unknown): string {
		if (v === null || v === undefined || v === '') return '—';
		return typeof v === 'object' ? JSON.stringify(v) : String(v);
	}

	let idsParam = $derived(selected.join(','));
</script>

<div class="filters">
	<label class="field">
		<span class="field-label">{m['data.bulk.filterName']()}</span>
		<input class="ctl" bind:value={name} oninput={() => (page = 1)} />
	</label>
	<label class="field">
		<span class="field-label">{m['data.bulk.filterMaterial']()}</span>
		<select class="ctl" bind:value={material} onchange={() => (page = 1)}>
			<option value="">{m['data.all']()}</option>
			{#each materials as mat (mat)}<option value={mat}>{mat}</option>{/each}
		</select>
	</label>
	<label class="field">
		<span class="field-label">{m['data.bulk.filterLocation']()}</span>
		<select class="ctl" bind:value={location} onchange={() => (page = 1)}>
			<option value="">{m['data.all']()}</option>
			{#each locations as loc (loc)}<option value={loc}>{loc}</option>{/each}
		</select>
	</label>
	<Checkbox label={m['data.bulk.withArchived']()} bind:checked={archived} onchange={() => (page = 1)} />
</div>

<Card>
	<div class="sel-bar">
		<Checkbox label={m['data.bulk.selectPage']()} checked={allOnPage} onchange={(on) => togglePage(on)} />
		<button class="link" onclick={selectAllMatching}>{m['data.bulk.selectAll']({ count: total })}</button>
		{#if selected.length}
			<button class="link" onclick={() => (selected = [])}>{m['data.bulk.clear']()}</button>
		{/if}
		<span class="spacer"></span>
		<strong>{m['data.bulk.selected']({ count: selected.length })}</strong>
	</div>
	<div class="table-wrap">
		<table>
			<thead>
				<tr>
					<th class="cb"><span class="sr-only">{m['data.bulk.select']()}</span></th>
					<th>#</th>
					<th>{m['data.bulk.colFilament']()}</th>
					<th>{m['data.bulk.colLocation']()}</th>
					<th class="lot">{m['data.bulk.colLot']()}</th>
					<th class="r">{m['data.bulk.colRemaining']()}</th>
				</tr>
			</thead>
			<tbody class:dim={loading}>
				{#each rows as r (r.id)}
					<tr class:archived={r.archived}>
						<td class="cb">
							<input
								type="checkbox"
								aria-label={m['data.bulk.selectOne']({ id: r.id })}
								checked={selectedSet.has(r.id)}
								onchange={(e) => toggle(r.id, e.currentTarget.checked)}
							/>
						</td>
						<td class="num">{r.id}</td>
						<td>
							{[r.filament.vendor?.name, r.filament.name].filter(Boolean).join(' ')}
							<span class="dim">{r.filament.material ?? ''}</span>
							{#if r.archived}<span class="badge">{m['data.bulk.archivedBadge']()}</span>{/if}
						</td>
						<td>{r.location ?? '—'}</td>
						<td class="lot">{r.lot_nr ?? '—'}</td>
						<td class="r num">{r.remaining_weight != null ? weightAuto(r.remaining_weight) : '—'}</td>
					</tr>
				{:else}
					<tr><td colspan="6" class="dim">{loading ? m['data.loading']() : m['data.bulk.none']()}</td></tr>
				{/each}
			</tbody>
		</table>
	</div>
	<div class="pager">
		<Pagination
			{page}
			{pageSize}
			{total}
			onpage={(p) => (page = p)}
			onpagesize={(s) => {
				pageSize = s;
				page = 1;
			}}
		/>
	</div>
</Card>

{#if selected.length}
	<Card>
		<div class="pad">
			<h3>{m['data.bulk.withSelected']({ count: selected.length })}</h3>
			<div class="quick">
				<a
					class="link"
					href={api.exportUrl('spools', {
						ids: idsParam,
						allow_archived: 'true',
						delimiter: 'semicolon',
						bom: 'true'
					})}
					download>{m['data.bulk.exportSelected']()}</a
				>
				<a class="link" href={`${resolve('/labels')}?spools=${idsParam}`}>{m['data.bulk.printLabels']()}</a>
			</div>

			{#if auth.canEdit}
				<label class="field">
					<span class="field-label">{m['data.bulk.actionLabel']()}</span>
					<select class="ctl" bind:value={action}>
						{#each ACTIONS as a (a)}
							{#if a !== 'delete' || auth.canManage}<option value={a}>{actionName(a)}</option>{/if}
						{/each}
					</select>
				</label>

				{#if action === 'update'}
					<p class="dim small">{m['data.bulk.updateHint']()}</p>
					<div class="fields">
						<Checkbox label={m['data.bulk.colLocation']()} bind:checked={apply.location} />
						<input
							class="ctl"
							list="bulk-locations"
							bind:value={values.location}
							disabled={!apply.location}
							aria-label={m['data.bulk.colLocation']()}
						/>
						<datalist id="bulk-locations"
							>{#each locations as loc (loc)}<option value={loc}></option>{/each}</datalist
						>

						<Checkbox label={m['data.bulk.colFilament']()} bind:checked={apply.filament_id} />
						<select
							class="ctl"
							bind:value={values.filament_id}
							disabled={!apply.filament_id}
							aria-label={m['data.bulk.colFilament']()}
						>
							<option value="">—</option>
							{#each filaments as f (f.id)}<option value={String(f.id)}>{f.label}</option>{/each}
						</select>

						<Checkbox label={m['data.bulk.price']()} bind:checked={apply.price} />
						<input
							class="ctl"
							inputmode="decimal"
							bind:value={values.price}
							disabled={!apply.price}
							aria-label={m['data.bulk.price']()}
						/>

						<Checkbox label={m['data.bulk.colLot']()} bind:checked={apply.lot_nr} />
						<input
							class="ctl"
							bind:value={values.lot_nr}
							disabled={!apply.lot_nr}
							maxlength="64"
							aria-label={m['data.bulk.colLot']()}
						/>

						<Checkbox label={m['data.bulk.comment']()} bind:checked={apply.comment} />
						<input
							class="ctl"
							bind:value={values.comment}
							disabled={!apply.comment}
							maxlength="1024"
							aria-label={m['data.bulk.comment']()}
						/>

						<Checkbox label={m['data.bulk.extra']()} bind:checked={apply.extra} />
						<span class="pair">
							<input
								class="ctl"
								bind:value={values.extraKey}
								disabled={!apply.extra}
								placeholder={m['data.bulk.extraKey']()}
								aria-label={m['data.bulk.extraKey']()}
							/>
							<input
								class="ctl"
								bind:value={values.extraValue}
								disabled={!apply.extra}
								placeholder={m['data.bulk.extraValue']()}
								aria-label={m['data.bulk.extraValue']()}
							/>
						</span>
					</div>
				{/if}

				<div class="foot">
					<Button variant="outline" disabled={busy} onclick={() => send(true)}
						>{m['data.bulk.preview']()}</Button
					>
					<Button
						variant={action === 'delete' ? 'danger' : 'primary'}
						disabled={busy || !canRun}
						onclick={() => (confirming = true)}
					>
						{m['data.bulk.apply']({ count: result?.changed ?? 0 })}
					</Button>
				</div>

				{#if result}
					<div class="result" role="status">
						{#if result.dry_run}
							<p>{m['data.bulk.previewSummary']({ changed: result.changed, unchanged: result.unchanged })}</p>
						{:else}
							<p>{m['data.bulk.appliedSummary']({ changed: result.changed })}</p>
						{/if}
						{#if result.missing.length}
							<p class="err">{m['data.bulk.missing']({ ids: result.missing.join(', ') })}</p>
						{/if}
						{#each result.failed as f (f.id)}
							<p class="err">#{f.id} {f.label ?? ''}: {f.error}</p>
						{/each}
						{#if result.items.some((i) => Object.keys(i.changes).length)}
							<div class="table-wrap small-table">
								<table>
									<tbody>
										{#each result.items.filter((i) => Object.keys(i.changes).length) as it (it.id)}
											<tr>
												<td class="num">#{it.id}</td>
												<td>{it.label ?? ''}</td>
												<td>
													{#each Object.entries(it.changes) as [field, [from, to]] (field)}
														<div><span class="dim">{field}:</span> {show(from)} → {show(to)}</div>
													{/each}
												</td>
											</tr>
										{/each}
									</tbody>
								</table>
							</div>
						{/if}
					</div>
				{/if}
			{/if}
		</div>
	</Card>
{/if}

<ConfirmDialog
	open={confirming}
	title={m['data.bulk.confirmTitle']()}
	lines={[
		m['data.bulk.confirmBody']({ action: actionName(action), count: result?.changed ?? 0 }),
		...(action === 'delete' ? [m['data.bulk.confirmDelete']()] : [])
	]}
	confirmLabel={actionName(action)}
	onconfirm={() => send(false)}
	onclose={() => (confirming = false)}
	{busy}
/>

<style>
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 10px 14px;
		align-items: flex-end;
		margin-bottom: 12px;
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
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		min-width: 0;
	}
	.field .ctl {
		max-width: 320px;
	}
	.ctl:disabled {
		opacity: 0.5;
	}
	.sel-bar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 16px;
		padding: 4px 12px;
		border-bottom: 1px solid var(--border-soft);
		font-size: 12.5px;
	}
	.spacer {
		flex: 1;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
	a.link {
		text-decoration: none;
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.table-wrap {
		overflow-x: auto;
	}
	/* Phones: the lot number is the column least needed to pick spools, and without it
	   the table fits a 320px screen instead of scrolling sideways. */
	@media (max-width: 480px) {
		.lot {
			display: none;
		}
		th,
		td {
			padding: 6px 6px;
		}
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 12.5px;
	}
	th,
	td {
		text-align: left;
		padding: 6px 10px;
		border-bottom: 1px solid var(--border-soft);
		vertical-align: top;
	}
	th {
		color: var(--text-dim);
		font-weight: 500;
	}
	.cb {
		width: 32px;
	}
	.cb input {
		width: 18px;
		height: 18px;
		margin: 0;
	}
	.r {
		text-align: right;
	}
	.num {
		font-variant-numeric: tabular-nums;
	}
	.dim {
		color: var(--text-dim);
	}
	tbody.dim {
		opacity: 0.6;
	}
	tr.archived {
		color: var(--text-muted);
	}
	.badge {
		font-size: 11px;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		margin-left: 4px;
	}
	.pager {
		padding: 4px 12px;
	}
	.pad {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 0;
	}
	.quick {
		display: flex;
		gap: 16px;
		flex-wrap: wrap;
	}
	.small {
		font-size: 12px;
		margin: 0;
	}
	.fields {
		display: grid;
		grid-template-columns: max-content minmax(0, 420px);
		gap: 2px 12px;
		align-items: center;
	}
	.pair {
		display: flex;
		gap: 6px;
	}
	.pair .ctl {
		flex: 1;
	}
	.foot {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}
	.result {
		font-size: 12.5px;
	}
	.result p {
		margin: 0 0 6px;
	}
	.err {
		color: var(--danger);
	}
	.small-table {
		max-height: 320px;
		overflow-y: auto;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
	}
	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}
	@media (max-width: 640px) {
		.fields {
			grid-template-columns: 1fr;
		}
	}
</style>
