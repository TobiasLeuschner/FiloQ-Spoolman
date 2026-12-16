<script lang="ts">
	// Past imports, newest first, each revertible as a whole as long as nothing it wrote has
	// changed since.
	import Card from '../Card.svelte';
	import Pagination from '../Pagination.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import * as api from '$lib/api/dataTransfer';
	import { HttpError, isAbortError } from '$lib/api/http';
	import { formatDateTime } from '$lib/utils/datetime';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { keyPart } from '$lib/utils/messageKey';
	import * as m from '$lib/paraglide/messages';

	let { reload = 0 }: { reload?: number } = $props();

	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const entityLabel = (e: string) => messages[`data.entity.${e}`]?.() ?? e;
	const actionLabel = (a: string) => messages[`data.import.action.${keyPart(a)}`]?.() ?? a;

	let items = $state<api.ImportBatch[]>([]);
	let total = $state(0);
	let page = $state(1);
	let pageSize = $state(20);
	let loading = $state(true);
	let refresh = $state(0);
	let reverting = $state<api.ImportBatch | null>(null);
	let busy = $state(false);
	let conflicts = $state<{ id: number; list: string[] } | null>(null);

	$effect(() => {
		void reload;
		void refresh;
		const offset = (page - 1) * pageSize;
		const limit = pageSize;
		const ctl = new AbortController();
		loading = true;
		api
			.batches(limit, offset, ctl.signal)
			.then((res) => {
				items = res.items;
				total = res.total;
				loading = false;
			})
			.catch((e) => {
				if (!isAbortError(e, ctl.signal)) loading = false;
			});
		return () => ctl.abort();
	});

	async function confirmRevert() {
		if (!reverting) return;
		const batch = reverting;
		busy = true;
		try {
			await api.revert(batch.id);
			toasts.success(m['data.journal.reverted']());
			conflicts = null;
			refresh++;
		} catch (e) {
			if (e instanceof HttpError && e.status === 409 && Array.isArray(e.body?.conflicts)) {
				conflicts = { id: batch.id, list: e.body.conflicts as string[] };
			} else toasts.error(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
			reverting = null;
		}
	}

	function counts(b: api.ImportBatch): string {
		const rows = (b.summary.rows ?? {}) as Record<string, unknown>;
		return Object.entries(rows)
			.filter(([, v]) => typeof v === 'number' && v > 0)
			.map(([k, v]) => `${actionLabel(k)}: ${v}`)
			.join(' · ');
	}
</script>

<Card divided>
	{#if loading && items.length === 0}
		<div class="row dim">{m['data.loading']()}</div>
	{:else if items.length === 0}
		<div class="row dim">{m['data.journal.empty']()}</div>
	{:else}
		{#each items as b (b.id)}
			<div class="row">
				<div class="info">
					<div class="name">
						{b.filename || m['data.journal.noName']()}
						<span class="badge">{entityLabel(b.entity)}</span>
						{#if b.status === 'reverted'}<span class="badge">{m['data.journal.revertedBadge']()}</span>{/if}
					</div>
					<div class="sub">
						{[
							formatDateTime(b.created),
							b.actor_name,
							counts(b),
							b.reverted ? m['data.journal.revertedAt']({ date: formatDateTime(b.reverted) }) : ''
						]
							.filter(Boolean)
							.join(' · ')}
					</div>
					{#if conflicts?.id === b.id}
						<div class="conflicts" role="alert">
							<strong>{m['data.journal.conflicts']()}</strong>
							<ul>
								{#each conflicts.list as c, i (i)}<li>{c}</li>{/each}
							</ul>
						</div>
					{/if}
				</div>
				{#if b.status === 'applied'}
					<button class="link danger" onclick={() => (reverting = b)}>{m['data.journal.revert']()}</button>
				{/if}
			</div>
		{/each}
	{/if}
</Card>

{#if total > pageSize}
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
{/if}

<ConfirmDialog
	open={reverting !== null}
	title={m['data.journal.revertTitle']()}
	lines={[m['data.journal.revertBody']()]}
	confirmLabel={m['data.journal.revert']()}
	onconfirm={confirmRevert}
	onclose={() => (reverting = null)}
	{busy}
/>

<style>
	.row {
		display: flex;
		gap: 12px;
		align-items: flex-start;
		padding: 12px 16px;
	}
	.dim {
		color: var(--text-muted);
		font-size: 13px;
	}
	.info {
		flex: 1;
		min-width: 0;
	}
	.name {
		font-size: 13.5px;
		font-weight: 600;
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: center;
		overflow-wrap: anywhere;
	}
	.badge {
		font-size: 11px;
		font-weight: 400;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		color: var(--text-muted);
	}
	.sub {
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
	}
	.conflicts {
		margin-top: 8px;
		font-size: 12px;
		color: var(--danger);
	}
	.conflicts ul {
		margin: 4px 0 0;
		padding-left: 18px;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
	.link.danger {
		color: var(--danger);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
</style>
