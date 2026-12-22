<script lang="ts">
	import { CATEGORIES } from '$lib/api/history';
	import { KNOWN_SOURCES, categoryLabel, sourceLabel } from '$lib/history/format';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		category: string;
		source: string;
		/** Calendar days as a date input gives them (YYYY-MM-DD); empty for none. */
		dateFrom: string;
		dateTo: string;
		/** Called after any filter changes, e.g. to go back to the first page. */
		onchange?: () => void;
	}

	let {
		category = $bindable(),
		source = $bindable(),
		dateFrom = $bindable(),
		dateTo = $bindable(),
		onchange
	}: Props = $props();
</script>

<div class="filters">
	<label>
		<span class="lbl">{m['history.filter.category']()}</span>
		<select bind:value={category} onchange={() => onchange?.()}>
			<option value="">{m['history.filter.all']()}</option>
			{#each CATEGORIES as c (c)}
				<option value={c}>{categoryLabel(c)}</option>
			{/each}
		</select>
	</label>
	<label>
		<span class="lbl">{m['history.filter.source']()}</span>
		<select bind:value={source} onchange={() => onchange?.()}>
			<option value="">{m['history.filter.all']()}</option>
			{#each KNOWN_SOURCES as s (s)}
				<option value={s}>{sourceLabel(s)}</option>
			{/each}
		</select>
	</label>
	<label>
		<span class="lbl">{m['history.filter.from']()}</span>
		<input type="date" bind:value={dateFrom} onchange={() => onchange?.()} />
	</label>
	<label>
		<span class="lbl">{m['history.filter.to']()}</span>
		<input type="date" bind:value={dateTo} onchange={() => onchange?.()} />
	</label>
</div>

<style>
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
		align-items: flex-end;
		margin-bottom: 12px;
	}
	.lbl {
		display: block;
		font-size: 11px;
		color: var(--text-dim);
		margin-bottom: 2px;
	}
	select,
	input {
		font: inherit;
		font-size: 13px;
		color: var(--text);
		background: var(--input-bg);
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		padding: 4px 6px;
		max-width: 100%;
	}
</style>
