<script lang="ts">
	// "Run workflow" on a spool (or filament, manufacturer): the switched-on workflows with a
	// "Run by hand" trigger for this kind of record. Shows nothing when there are none, or
	// when the user may not run workflows.
	import WorkflowIcon from '@lucide/svelte/icons/workflow';
	import Button from '../Button.svelte';
	import RunDialog from './RunDialog.svelte';
	import * as api from '$lib/api/workflows';
	import { auth } from '$lib/stores/auth.svelte';
	import * as m from '$lib/paraglide/messages';
	import './workflows.css';

	type Manual = Awaited<ReturnType<typeof api.manual>>[number];

	let { entityType, entityId }: { entityType: 'spool' | 'filament' | 'vendor'; entityId: number } = $props();

	let canRun = $derived(!auth.enabled || auth.canEdit);
	let workflows = $state<Manual[]>([]);
	let menuOpen = $state(false);
	let running = $state<Manual | null>(null);

	$effect(() => {
		if (!canRun) return;
		const ac = new AbortController();
		api
			.manual(entityType, ac.signal)
			.then((list) => (workflows = list))
			.catch(() => (workflows = []));
		return () => ac.abort();
	});

	function pick(w: Manual) {
		menuOpen = false;
		running = w;
	}
</script>

{#if canRun && workflows.length}
	<div class="wrap">
		{#if workflows.length === 1}
			<Button variant="outline" title={workflows[0].name} onclick={() => pick(workflows[0])}>
				<WorkflowIcon size={15} /> <span class="btn-label">{workflows[0].name}</span>
			</Button>
		{:else}
			<Button variant="outline" title={m['workflows.runOn']()} onclick={() => (menuOpen = !menuOpen)}>
				<WorkflowIcon size={15} /> <span class="btn-label">{m['workflows.runOn']()}</span>
			</Button>
			{#if menuOpen}
				<div class="menu" role="menu">
					{#each workflows as w (w.id)}
						<button type="button" role="menuitem" class="item" onclick={() => pick(w)}>{w.name}</button>
					{/each}
				</div>
			{/if}
		{/if}
	</div>
{/if}

{#if running}
	<RunDialog workflow={running} entity={entityType} presetIds={[entityId]} onclose={() => (running = null)} />
{/if}

<style>
	.wrap {
		position: relative;
	}
	.menu {
		position: absolute;
		right: 0;
		top: calc(100% + 4px);
		z-index: 30;
		min-width: 200px;
		padding: 4px;
		display: flex;
		flex-direction: column;
		background: var(--surface);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-md);
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
	}
	.item {
		all: unset;
		cursor: pointer;
		padding: 7px 10px;
		font-size: 13px;
		border-radius: var(--radius-sm);
	}
	.item:hover,
	.item:focus-visible {
		background: var(--accent-wash-soft);
	}
</style>
