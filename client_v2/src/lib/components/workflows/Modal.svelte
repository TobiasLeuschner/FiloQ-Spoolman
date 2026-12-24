<script lang="ts">
	// A plain dialog for the workflow pages: a title, content and a row of buttons.
	import X from '@lucide/svelte/icons/x';
	import type { Snippet } from 'svelte';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		title: string;
		wide?: boolean;
		onclose: () => void;
		children: Snippet;
		actions?: Snippet;
	}
	let { title, wide = false, onclose, children, actions }: Props = $props();
	let box = $state<HTMLDivElement | null>(null);
	$effect(() => {
		const opener = document.activeElement as HTMLElement | null;
		box?.focus();
		return () => opener?.focus();
	});
</script>

<div class="backdrop" role="presentation" onclick={onclose}></div>
<div
	bind:this={box}
	class="dialog"
	class:wide
	role="dialog"
	aria-modal="true"
	aria-label={title}
	tabindex="-1"
	onkeydown={(e) => {
		if (e.key === 'Escape') onclose();
	}}
>
	<div class="head">
		<h2>{title}</h2>
		<button type="button" class="wf-icon-btn" aria-label={m['workflows.close']()} onclick={onclose}
			><X size={16} /></button
		>
	</div>
	<div class="body">{@render children()}</div>
	{#if actions}<div class="actions">{@render actions()}</div>{/if}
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
		top: 8vh;
		left: 50%;
		transform: translateX(-50%);
		width: min(480px, 94vw);
		max-height: 84vh;
		display: flex;
		flex-direction: column;
		gap: 12px;
		padding: 16px;
		background: var(--surface);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-lg);
		box-shadow: 0 12px 40px rgba(0, 0, 0, 0.4);
		outline: none;
	}
	.dialog.wide {
		width: min(760px, 94vw);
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
	.body {
		overflow: auto;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	.actions {
		flex: none;
		display: flex;
		justify-content: flex-end;
		gap: 8px;
	}
</style>
