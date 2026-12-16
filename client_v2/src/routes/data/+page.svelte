<script lang="ts">
	import ImportWizard from '$components/data/ImportWizard.svelte';
	import ImportJournal from '$components/data/ImportJournal.svelte';
	import Export from '$components/data/Export.svelte';
	import BulkEdit from '$components/data/BulkEdit.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import * as m from '$lib/paraglide/messages';

	type Tab = 'bulk' | 'export' | 'import' | 'journal';
	let tabs = $derived<{ id: Tab; label: string }[]>([
		{ id: 'bulk', label: m['data.tab.bulk']() },
		{ id: 'export', label: m['data.tab.export']() },
		...(auth.canManage
			? [
					{ id: 'import' as Tab, label: m['data.tab.import']() },
					{ id: 'journal' as Tab, label: m['data.tab.journal']() }
				]
			: [])
	]);
	let current = $derived<Tab>(tabs.find((t) => t.id === page.url.searchParams.get('tab'))?.id ?? 'bulk');
	let journalReload = $state(0);

	function select(id: Tab) {
		const url = new URL(page.url);
		url.searchParams.set('tab', id);
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- same page, only the query changes
		void goto(url, { replaceState: true, noScroll: true, keepFocus: true });
	}

	function onKey(e: KeyboardEvent, i: number) {
		const dir = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
		if (!dir) return;
		e.preventDefault();
		const next = tabs[(i + dir + tabs.length) % tabs.length];
		select(next.id);
		document.getElementById(`dtab-${next.id}`)?.focus();
	}
</script>

<svelte:head>
	<title>{m['documentTitle.data']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<h1 class="title">{m['data.title']()}</h1>
		<p class="desc">{m['data.desc']()}</p>

		{#if !auth.canRead}
			<p class="desc">{m['auth.forbidden']()}</p>
		{:else}
			<div class="tabs" role="tablist" aria-label={m['data.title']()}>
				{#each tabs as t, i (t.id)}
					<button
						id="dtab-{t.id}"
						role="tab"
						class="tab"
						aria-selected={current === t.id}
						aria-controls="dpanel"
						tabindex={current === t.id ? 0 : -1}
						onclick={() => select(t.id)}
						onkeydown={(e) => onKey(e, i)}>{t.label}</button
					>
				{/each}
			</div>
			<div id="dpanel" role="tabpanel" aria-labelledby="dtab-{current}">
				{#if current === 'bulk'}
					<BulkEdit />
				{:else if current === 'export'}
					<Export />
				{:else if current === 'import'}
					<ImportWizard onimported={() => journalReload++} />
				{:else}
					<ImportJournal reload={journalReload} />
				{/if}
			</div>
		{/if}
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-height: 0;
		padding: 22px 24px 48px;
	}
	.wrap {
		max-width: 1000px;
		margin: 0 auto;
		display: flex;
		flex-direction: column;
	}
	.wrap > :global(* + .card),
	#dpanel > :global(* + *) {
		margin-top: 12px;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
		margin: 0;
	}
	.desc {
		margin: 3px 0 14px;
		font-size: 12px;
		color: var(--text-dim);
	}
	.tabs {
		display: flex;
		gap: 4px;
		border-bottom: 1px solid var(--border);
		margin-bottom: 16px;
		/* Wrap onto a second line on phones rather than scrolling sideways. */
		flex-wrap: wrap;
	}
	.tab {
		all: unset;
		cursor: pointer;
		padding: 10px 12px;
		font-size: 13px;
		color: var(--text-muted);
		border-bottom: 2px solid transparent;
		margin-bottom: -1px;
		white-space: nowrap;
	}
	.tab[aria-selected='true'] {
		color: var(--text);
		border-bottom-color: var(--accent);
		font-weight: 600;
	}
	.tab:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}
	@media (max-width: 720px) {
		.page {
			padding: 16px 12px 40px;
		}
	}
</style>
