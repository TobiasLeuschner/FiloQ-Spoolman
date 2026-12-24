<script lang="ts">
	// Name/value pairs with templates: query parameters, headers, form fields.
	import Plus from '@lucide/svelte/icons/plus';
	import Trash from '@lucide/svelte/icons/trash-2';
	import TemplateInput from './TemplateInput.svelte';
	import * as m from '$lib/paraglide/messages';

	interface Pair {
		key: string;
		value: string;
	}
	interface Props {
		value: Pair[] | null | undefined;
		stepId: string;
		disabled?: boolean;
		onchange: (value: Pair[]) => void;
	}
	let { value, stepId, disabled = false, onchange }: Props = $props();
	let pairs = $derived(Array.isArray(value) ? value : []);

	function set(i: number, patch: Partial<Pair>) {
		onchange(pairs.map((p, j) => (j === i ? { ...p, ...patch } : p)));
	}
</script>

<div class="list">
	{#each pairs as p, i (i)}
		<div class="pair">
			<input
				class="wf-ctl name"
				aria-label={m['workflows.kv.name']()}
				placeholder={m['workflows.kv.name']()}
				{disabled}
				value={p.key}
				oninput={(e) => set(i, { key: e.currentTarget.value })}
			/>
			<div class="val">
				<TemplateInput
					value={p.value}
					{stepId}
					{disabled}
					label={m['workflows.kv.value']()}
					placeholder={m['workflows.kv.value']()}
					onchange={(v) => set(i, { value: v })}
				/>
			</div>
			{#if !disabled}
				<button
					type="button"
					class="wf-icon-btn"
					aria-label={m['workflows.remove']()}
					onclick={() => onchange(pairs.filter((_, j) => j !== i))}><Trash size={14} /></button
				>
			{/if}
		</div>
	{/each}
	{#if !disabled}
		<button type="button" class="wf-link add" onclick={() => onchange([...pairs, { key: '', value: '' }])}>
			<Plus size={13} />
			{m['workflows.kv.add']()}
		</button>
	{/if}
</div>

<style>
	.list {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.pair {
		display: flex;
		gap: 6px;
		align-items: flex-start;
	}
	.name {
		width: 38%;
		flex: none;
	}
	.val {
		flex: 1;
		min-width: 0;
	}
	.add {
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}
</style>
