<script lang="ts">
	// Every run of every workflow: filter by workflow and status, open a run's step log,
	// cancel one that waits.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import Pagination from '../Pagination.svelte';
	import RunLog from './RunLog.svelte';
	import type { Execution, ExecutionDetail, Workflow } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { statusLabel } from '$lib/workflows/status';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { formatDateTime } from '$lib/utils/datetime';
	import * as m from '$lib/paraglide/messages';

	const PAGE = 50;
	const STATUSES = [
		'success',
		'partial',
		'failed',
		'skipped',
		'scheduled',
		'pending',
		'running',
		'cancelled'
	];
	let admin = $derived(!auth.enabled || auth.isAdmin);

	let workflows = $state<Workflow[]>([]);
	let workflowId = $state('');
	let status = $state('');
	let page = $state(1);
	let items = $state<Execution[] | null>(null);
	let total = $state(0);
	let error = $state<string | null>(null);
	let open = $state<ExecutionDetail | null>(null);
	let reload = $state(0);

	$effect(() => {
		api
			.list()
			.then((w) => (workflows = w))
			.catch(() => {});
	});
	$effect(() => {
		void reload;
		const filter: api.ExecutionFilter = {};
		if (workflowId) filter.workflow_id = Number(workflowId);
		if (status) filter.status = status;
		const ac = new AbortController();
		api
			.executions(filter, PAGE, (page - 1) * PAGE, ac.signal)
			.then((p) => {
				items = p.items;
				total = p.total;
				error = null;
			})
			.catch((e) => !ac.signal.aborted && (error = api.refusal(e).message));
		return () => ac.abort();
	});

	async function toggle(r: Execution) {
		if (open?.id === r.id) {
			open = null;
			return;
		}
		try {
			open = await api.execution(r.id);
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
	async function cancel(r: Execution) {
		try {
			await api.cancelExecution(r.id);
			reload += 1;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
	function duration(r: Execution): string {
		if (r.duration_ms === null) return '';
		return r.duration_ms < 1000 ? `${r.duration_ms} ms` : `${(r.duration_ms / 1000).toFixed(1)} s`;
	}
</script>

<div class="wrap">
	<div class="filters">
		<label class="wf-field">
			<span class="wf-label">{m['workflows.history.workflow']()}</span>
			<select class="wf-ctl" bind:value={workflowId} onchange={() => (page = 1)}>
				<option value="">{m['workflows.history.all']()}</option>
				{#each workflows as w (w.id)}<option value={String(w.id)}>{w.name}</option>{/each}
			</select>
		</label>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.history.status']()}</span>
			<select class="wf-ctl" bind:value={status} onchange={() => (page = 1)}>
				<option value="">{m['workflows.history.all']()}</option>
				{#each STATUSES as s (s)}<option value={s}>{statusLabel(s)}</option>{/each}
			</select>
		</label>
		<span class="spacer"></span>
		<Button variant="outline" onclick={() => (reload += 1)}>{m['workflows.history.refresh']()}</Button>
	</div>

	{#if error}
		<p class="wf-error" role="alert">{error}</p>
	{:else if !items}
		<p class="wf-dim">{m['workflows.loading']()}</p>
	{:else}
		<Card divided>
			{#each items as r (r.id)}
				<div>
					<button type="button" class="run" aria-expanded={open?.id === r.id} onclick={() => toggle(r)}>
						<span class="wf-badge wf-status-{r.status}">{statusLabel(r.status)}</span>
						<span class="when">{formatDateTime(r.created)}</span>
						<span class="name">{r.workflow_name}</span>
						<span class="wf-dim">{r.entity_type ? `${r.entity_type} #${r.entity_id}` : ''}</span>
						<span class="wf-dim grow">{r.error ?? r.summary ?? ''}</span>
						<span class="wf-dim">{duration(r)}</span>
					</button>
					{#if open?.id === r.id}
						<div class="detail">
							<p class="wf-help">
								{m['workflows.history.trigger']()}: {r.trigger_type}
								{#if r.source}· {m['workflows.history.source']()}: {r.source}{/if}
								· {m['workflows.editor.revision']({ revision: r.workflow_revision })}
								{#if r.resume_at}· {m['workflows.history.resumes']()} {formatDateTime(r.resume_at)}{/if}
							</p>
							<RunLog log={open.steps} />
							{#if admin && (r.status === 'pending' || r.status === 'scheduled')}
								<div>
									<Button variant="danger" onclick={() => cancel(r)}>{m['workflows.history.cancel']()}</Button
									>
								</div>
							{/if}
						</div>
					{/if}
				</div>
			{:else}
				<p class="pad wf-dim">{m['workflows.history.empty']()}</p>
			{/each}
		</Card>
		{#if total > PAGE}
			<Pagination {page} {total} pageSize={PAGE} onpage={(p: number) => (page = p)} onpagesize={() => {}} />
		{/if}
	{/if}
</div>

<style>
	.wrap {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.filters {
		display: flex;
		gap: 12px;
		align-items: flex-end;
		flex-wrap: wrap;
	}
	.spacer {
		flex: 1;
	}
	.run {
		all: unset;
		box-sizing: border-box;
		cursor: pointer;
		display: flex;
		gap: 10px;
		align-items: baseline;
		padding: 9px 14px;
		width: 100%;
		font-size: 12.5px;
		flex-wrap: wrap;
	}
	.run:hover,
	.run:focus-visible {
		background: var(--accent-wash-soft);
	}
	.when {
		white-space: nowrap;
	}
	.name {
		font-weight: 600;
	}
	.grow {
		flex: 1;
		min-width: 120px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.detail {
		padding: 4px 14px 14px;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.pad {
		padding: 14px;
	}
</style>
