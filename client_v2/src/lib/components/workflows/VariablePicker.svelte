<script lang="ts">
	// A searchable list of the variables a step can use, grouped by where they come from.
	// Picking one hands its path to the caller, which decides how to insert it.
	import X from '@lucide/svelte/icons/x';
	import type { Variable } from '$lib/workflows/model';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		variables: Variable[];
		onpick: (path: string) => void;
		onclose: () => void;
	}
	let { variables, onpick, onclose }: Props = $props();

	let query = $state('');
	let input = $state<HTMLInputElement | null>(null);
	$effect(() => input?.focus());

	let groups = $derived.by(() => {
		const q = query.trim().toLowerCase();
		const found = variables.filter(
			(v) => !q || v.path.toLowerCase().includes(q) || v.label.toLowerCase().includes(q)
		);
		const byGroup: Record<string, Variable[]> = {};
		for (const v of found.slice(0, 400)) (byGroup[v.group] ??= []).push(v);
		return Object.entries(byGroup);
	});
</script>

<div
	class="picker"
	role="dialog"
	aria-label={m['workflows.vars.title']()}
	tabindex="-1"
	onkeydown={(e) => {
		if (e.key === 'Escape') {
			e.stopPropagation();
			onclose();
		}
	}}
>
	<div class="head">
		<input
			bind:this={input}
			class="wf-ctl search"
			placeholder={m['workflows.vars.search']()}
			aria-label={m['workflows.vars.search']()}
			bind:value={query}
		/>
		<button type="button" class="wf-icon-btn" aria-label={m['workflows.close']()} onclick={onclose}
			><X size={15} /></button
		>
	</div>
	<div class="list">
		{#each groups as [group, items] (group)}
			<div class="group">{group}</div>
			{#each items as v (v.path)}
				<button type="button" class="item" onclick={() => onpick(v.path)}>
					<span class="label">{v.label}</span>
					<code class="path">{v.path}</code>
				</button>
			{/each}
		{:else}
			<div class="wf-dim empty">{m['workflows.vars.none']()}</div>
		{/each}
	</div>
</div>

<style>
	.picker {
		position: absolute;
		z-index: 30;
		right: 0;
		top: calc(100% + 4px);
		width: min(420px, 90vw);
		background: var(--surface-raised);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-md);
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
		display: flex;
		flex-direction: column;
		max-height: 360px;
	}
	.head {
		display: flex;
		gap: 4px;
		padding: 8px;
		border-bottom: 1px solid var(--border-soft);
	}
	.search {
		flex: 1;
	}
	.list {
		overflow: auto;
		padding: 4px 0 8px;
	}
	.group {
		font-size: 11px;
		font-weight: 700;
		color: var(--text-dim);
		padding: 8px 12px 2px;
	}
	.item {
		all: unset;
		box-sizing: border-box;
		cursor: pointer;
		display: flex;
		justify-content: space-between;
		gap: 10px;
		width: 100%;
		padding: 5px 12px;
		font-size: 12.5px;
	}
	.item:hover,
	.item:focus-visible {
		background: var(--accent-wash);
	}
	.label {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.path {
		font-family: var(--font-mono);
		font-size: 11px;
		color: var(--text-muted);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 60%;
	}
	.empty {
		padding: 10px 12px;
	}
</style>
