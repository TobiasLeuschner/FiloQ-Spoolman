<script lang="ts">
	// The step log of a run or a simulation, indented by nesting.
	import type { LogEntry } from '$lib/api/workflows';
	import { formatDateTime } from '$lib/utils/datetime';
	import { statusLabel } from '$lib/workflows/status';

	let { log }: { log: LogEntry[] } = $props();
	let openDetail = $state<Record<number, boolean>>({});
</script>

<ol class="log">
	{#each log as entry, i (i)}
		<li style:padding-left="{entry.depth * 18}px">
			<span class="wf-badge wf-status-{entry.status}">{statusLabel(entry.status)}</span>
			<span class="text">
				{#if entry.name}<strong>{entry.name}</strong>{/if}
				{entry.message}
			</span>
			{#if entry.at}<span class="wf-dim at">{formatDateTime(entry.at)}</span>{/if}
			{#if entry.detail && Object.keys(entry.detail).length}
				<button
					type="button"
					class="wf-link"
					aria-expanded={!!openDetail[i]}
					onclick={() => (openDetail[i] = !openDetail[i])}>…</button
				>
				{#if openDetail[i]}<pre class="wf-pre">{JSON.stringify(entry.detail, null, 2)}</pre>{/if}
			{/if}
		</li>
	{:else}
		<li class="wf-dim">—</li>
	{/each}
</ol>

<style>
	.log {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 5px;
		font-size: 12.5px;
	}
	li {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 6px;
	}
	.text {
		flex: 1;
		min-width: 200px;
	}
	.at {
		font-size: 11px;
	}
	pre {
		flex-basis: 100%;
	}
</style>
