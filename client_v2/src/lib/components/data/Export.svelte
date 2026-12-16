<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Every href here is an API download URL, not an app route. */
	// Downloads as CSV. Cells a spreadsheet would run as a formula are escaped by the server.
	import Card from '../Card.svelte';
	import Checkbox from '../Checkbox.svelte';
	import Download from '@lucide/svelte/icons/download';
	import * as api from '$lib/api/dataTransfer';
	import { getJson } from '$lib/api/http';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';

	let delimiter = $state<api.Delimiter>('semicolon');
	let bom = $state(true);
	let archived = $state(false);
	let location = $state('');
	let locations = $state<string[]>([]);
	let historyFrom = $state('');
	let historyTo = $state('');

	$effect(() => {
		const ctl = new AbortController();
		getJson<string[]>('/location', {}, ctl.signal)
			.then((l) => (locations = l.filter(Boolean)))
			.catch(() => {});
		return () => ctl.abort();
	});

	let common = $derived({ delimiter, bom: bom ? 'true' : undefined });
	function day(ymd: string, plus = 0): string | undefined {
		if (!ymd) return undefined;
		const [y, mo, d] = ymd.split('-').map(Number);
		return new Date(y, mo - 1, d + plus).toISOString();
	}
	let historyUrl = $derived(
		api.downloadUrl('/history/export', {
			delimiter,
			bom: bom ? 'true' : undefined,
			date_from: day(historyFrom),
			date_to: day(historyTo, 1)
		})
	);
</script>

<Card>
	<div class="pad">
		<div class="opts">
			<label class="field">
				<span class="field-label">{m['data.export.delimiter']()}</span>
				<select class="ctl" bind:value={delimiter}>
					<option value="semicolon">; {m['data.export.semicolonHint']()}</option>
					<option value="comma">,</option>
					<option value="tab">Tab</option>
				</select>
			</label>
			<Checkbox label={m['data.export.bom']()} bind:checked={bom} />
		</div>

		<h3>{m['data.entity.spool']()}</h3>
		<div class="opts">
			<label class="field">
				<span class="field-label">{m['data.bulk.filterLocation']()}</span>
				<select class="ctl" bind:value={location}>
					<option value="">{m['data.all']()}</option>
					{#each locations as l (l)}<option value={l}>{l}</option>{/each}
				</select>
			</label>
			<Checkbox label={m['data.bulk.withArchived']()} bind:checked={archived} />
			<a
				class="dl"
				href={api.exportUrl('spools', {
					...common,
					location: location || undefined,
					allow_archived: archived ? 'true' : undefined
				})}
				download><Download size={14} /> {m['data.export.download']()}</a
			>
		</div>

		<h3>{m['data.export.catalog']()}</h3>
		<div class="opts">
			<a class="dl" href={api.exportUrl('filaments', common)} download
				><Download size={14} /> {m['data.entity.filament']()}</a
			>
			<a class="dl" href={api.exportUrl('vendors', common)} download
				><Download size={14} /> {m['data.entity.vendor']()}</a
			>
			<a class="dl" href={api.exportUrl('locations', common)} download
				><Download size={14} /> {m['data.entity.location']()}</a
			>
		</div>

		<h3>{m['data.export.history']()}</h3>
		<div class="opts">
			<label class="field">
				<span class="field-label">{m['data.export.from']()}</span>
				<input class="ctl" type="date" bind:value={historyFrom} />
			</label>
			<label class="field">
				<span class="field-label">{m['data.export.to']()}</span>
				<input class="ctl" type="date" bind:value={historyTo} />
			</label>
			<a class="dl" href={historyUrl} download><Download size={14} /> {m['data.export.download']()}</a>
		</div>

		<p class="hint">
			{m['data.export.more']()}
			<a href={resolve('/statistics')}>{m['nav.statistics']()}</a>
		</p>
	</div>
</Card>

<style>
	.pad {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 10px 0 0;
	}
	.opts {
		display: flex;
		flex-wrap: wrap;
		gap: 10px 16px;
		align-items: flex-end;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
	.field-label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.ctl {
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
	}
	.dl {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 40px;
		color: var(--accent-link);
		font-size: 13px;
		text-decoration: none;
	}
	.dl:hover {
		color: var(--accent-link-hover);
	}
	.hint {
		font-size: 12px;
		color: var(--text-dim);
		margin: 8px 0 0;
	}
	.hint a {
		color: var(--accent-link);
	}
</style>
