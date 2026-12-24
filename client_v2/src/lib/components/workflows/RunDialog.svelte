<script lang="ts">
	// Run a workflow by hand, for the records its "Run by hand" trigger asks for.
	import Button from '../Button.svelte';
	import Modal from './Modal.svelte';
	import RunLog from './RunLog.svelte';
	import type { Execution, ExecutionDetail, Workflow } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { statusLabel } from '$lib/workflows/status';
	import * as m from '$lib/paraglide/messages';

	let {
		workflow,
		presetIds = [],
		onclose
	}: { workflow: Workflow; presetIds?: number[]; onclose: () => void } = $props();

	let entity = $derived.by(() => {
		const t = workflow.definition.triggers.find((x) => x.type === 'manual');
		const e = t?.config.entity;
		return typeof e === 'string' && e !== 'none' ? e : null;
	});
	let idsText = $state('');
	$effect(() => {
		if (presetIds.length) idsText = presetIds.join(', ');
	});
	let busy = $state(false);
	let error = $state<string | null>(null);
	let results = $state<Execution[] | null>(null);
	let detail = $state<ExecutionDetail | null>(null);

	let ids = $derived(
		idsText
			.split(/[\s,;]+/)
			.map((x) => Number(x))
			.filter((x) => Number.isInteger(x) && x > 0)
	);

	async function start() {
		busy = true;
		error = null;
		try {
			results = await api.run(workflow.id, entity, ids);
			if (results.length === 1) detail = await api.execution(results[0].id);
		} catch (e) {
			error = api.refusal(e).message;
		} finally {
			busy = false;
		}
	}
</script>

<Modal title={m['workflows.run.title']({ name: workflow.name })} wide={!!results} {onclose}>
	{#if !results}
		{#if entity}
			<label class="wf-field">
				<span class="wf-label"
					>{m['workflows.run.ids']({
						entity: m[`workflows.entity.${entity as 'spool' | 'filament' | 'vendor'}`]()
					})}</span
				>
				<input class="wf-ctl" bind:value={idsText} placeholder="12, 15, 22" />
			</label>
		{:else}
			<p>{m['workflows.run.confirm']()}</p>
		{/if}
	{:else}
		{#each results as r (r.id)}
			<p>
				<span class="wf-badge wf-status-{r.status}">{statusLabel(r.status)}</span>
				{r.entity_type ? `${r.entity_type} #${r.entity_id}` : ''}
				{r.summary ?? r.error ?? ''}
			</p>
		{/each}
		{#if detail}<RunLog log={detail.steps} />{/if}
	{/if}
	{#if error}<p class="wf-error" role="alert">{error}</p>{/if}
	{#snippet actions()}
		{#if results}
			<Button variant="primary" onclick={onclose}>{m['workflows.close']()}</Button>
		{:else}
			<Button variant="ghost" onclick={onclose}>{m['workflows.cancel']()}</Button>
			<Button variant="primary" disabled={busy || (!!entity && !ids.length)} onclick={start}
				>{m['workflows.run.start']()}</Button
			>
		{/if}
	{/snippet}
</Modal>
