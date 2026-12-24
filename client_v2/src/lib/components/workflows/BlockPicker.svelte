<script lang="ts">
	// Choose a trigger or a step: searchable, grouped by category, with the catalog's presets
	// ("Set first used") as entries of their own.
	import X from '@lucide/svelte/icons/x';
	import BlockIcon from './BlockIcon.svelte';
	import type { Block, Catalog } from '$lib/api/workflows';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		catalog: Catalog;
		kind: 'trigger' | 'action';
		/** Step types not allowed here (a wait inside a loop, for instance). */
		exclude?: string[];
		onpick: (block: Block, preset?: Record<string, unknown>) => void;
		onclose: () => void;
	}
	let { catalog, kind, exclude = [], onpick, onclose }: Props = $props();

	let query = $state('');
	let dialog = $state<HTMLDivElement | null>(null);
	let search = $state<HTMLInputElement | null>(null);
	let opener: HTMLElement | null = null;
	$effect(() => {
		opener = document.activeElement as HTMLElement | null;
		search?.focus();
		return () => opener?.focus();
	});

	interface Entry {
		key: string;
		block: Block;
		label: string;
		description: string;
		preset?: Record<string, unknown>;
	}

	let sections = $derived.by(() => {
		const blocks = (kind === 'trigger' ? catalog.triggers : catalog.actions).filter(
			(b) => !exclude.includes(b.type)
		);
		const q = query.trim().toLowerCase();
		const entries: Entry[] = [];
		for (const b of blocks) {
			entries.push({ key: b.type, block: b, label: b.label, description: b.description });
			for (const p of b.presets) {
				entries.push({
					key: `${b.type}:${p.id}`,
					block: b,
					label: p.label,
					description: p.description,
					preset: p.config
				});
			}
		}
		const found = entries.filter(
			(e) =>
				!q ||
				e.label.toLowerCase().includes(q) ||
				e.description.toLowerCase().includes(q) ||
				e.block.type.includes(q)
		);
		return catalog.categories
			.map((c) => ({ id: c.id, label: c.label, entries: found.filter((e) => e.block.category === c.id) }))
			.filter((s) => s.entries.length);
	});
</script>

<div class="backdrop" role="presentation" onclick={onclose}></div>
<div
	bind:this={dialog}
	class="dialog"
	role="dialog"
	aria-modal="true"
	aria-label={kind === 'trigger' ? m['workflows.picker.trigger']() : m['workflows.picker.action']()}
	tabindex="-1"
	onkeydown={(e) => {
		if (e.key === 'Escape') onclose();
	}}
>
	<div class="head">
		<h2>{kind === 'trigger' ? m['workflows.picker.trigger']() : m['workflows.picker.action']()}</h2>
		<button type="button" class="wf-icon-btn" aria-label={m['workflows.close']()} onclick={onclose}
			><X size={16} /></button
		>
	</div>
	<input
		bind:this={search}
		class="wf-ctl picker-search"
		placeholder={m['workflows.picker.search']()}
		aria-label={m['workflows.picker.search']()}
		bind:value={query}
	/>
	<div class="body">
		{#each sections as s (s.id)}
			<section>
				<h3>{s.label}</h3>
				<div class="items">
					{#each s.entries as e (e.key)}
						<button type="button" class="item" onclick={() => onpick(e.block, e.preset)}>
							<span class="icon"><BlockIcon name={e.block.icon} /></span>
							<span class="text">
								<span class="label">{e.label}</span>
								<span class="description">{e.description}</span>
							</span>
						</button>
					{/each}
				</div>
			</section>
		{:else}
			<p class="wf-dim">{m['workflows.picker.nothing']()}</p>
		{/each}
	</div>
</div>

<style>
	.backdrop {
		position: fixed;
		inset: 0;
		background: rgba(0, 0, 0, 0.45);
		z-index: 40;
	}
	.dialog {
		position: fixed;
		z-index: 41;
		inset: 6vh 50% auto auto;
		transform: translateX(50%);
		width: min(760px, 94vw);
		max-height: 86vh;
		display: flex;
		flex-direction: column;
		gap: 10px;
		padding: 16px;
		background: var(--surface);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-lg);
		box-shadow: 0 12px 40px rgba(0, 0, 0, 0.4);
	}
	.head {
		flex: none;
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	h2 {
		margin: 0;
		font-size: 15px;
	}
	h3 {
		font-size: 11.5px;
		color: var(--text-dim);
		margin: 10px 0 6px;
	}
	.picker-search {
		width: 100%;
		flex: none;
	}
	.body {
		overflow: auto;
	}
	.items {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
		gap: 6px;
	}
	.item {
		all: unset;
		box-sizing: border-box;
		cursor: pointer;
		display: flex;
		gap: 10px;
		padding: 9px 10px;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
	}
	.item:hover,
	.item:focus-visible {
		border-color: var(--accent);
		background: var(--accent-wash-soft);
	}
	.icon {
		color: var(--accent-soft);
		flex: none;
		padding-top: 1px;
	}
	.text {
		display: flex;
		flex-direction: column;
		gap: 2px;
		min-width: 0;
	}
	.label {
		font-size: 13px;
		font-weight: 600;
	}
	.description {
		font-size: 11.5px;
		color: var(--text-muted);
		line-height: 1.35;
	}
</style>
