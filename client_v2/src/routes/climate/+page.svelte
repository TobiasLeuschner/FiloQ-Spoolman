<script lang="ts">
	import ClimateOverview from '$components/sensors/ClimateOverview.svelte';
	import SensorSetup from '$components/sensors/SensorSetup.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import * as m from '$lib/paraglide/messages';

	type Tab = 'overview' | 'setup';
	// Without sign-in everyone is in charge, as everywhere else in the app.
	let admin = $derived(!auth.enabled || auth.isAdmin);
	let tabs = $derived<{ id: Tab; label: string }[]>([
		{ id: 'overview', label: m['sensors.tab.overview']() },
		...(admin ? [{ id: 'setup' as Tab, label: m['sensors.tab.setup']() }] : [])
	]);
	let current = $derived<Tab>(tabs.find((t) => t.id === page.url.searchParams.get('tab'))?.id ?? 'overview');

	function select(id: Tab) {
		const url = new URL(page.url);
		if (id === 'overview') url.searchParams.delete('tab');
		else url.searchParams.set('tab', id);
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- same page, only the query changes
		void goto(url, { replaceState: true, noScroll: true, keepFocus: true });
	}

	function onKey(e: KeyboardEvent, i: number) {
		const dir = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
		if (!dir) return;
		e.preventDefault();
		const next = tabs[(i + dir + tabs.length) % tabs.length];
		select(next.id);
		document.getElementById(`ctab-${next.id}`)?.focus();
	}
</script>

<svelte:head>
	<title>{m['documentTitle.climate']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<h1 class="title">{m['sensors.title']()}</h1>
		<p class="desc">{m['sensors.desc']()}</p>

		{#if !auth.canRead}
			<p class="desc">{m['auth.forbidden']()}</p>
		{:else}
			{#if tabs.length > 1}
				<div class="tabs" role="tablist" aria-label={m['sensors.title']()}>
					{#each tabs as t, i (t.id)}
						<button
							id="ctab-{t.id}"
							role="tab"
							class="tab"
							aria-selected={current === t.id}
							aria-controls="cpanel"
							tabindex={current === t.id ? 0 : -1}
							onclick={() => select(t.id)}
							onkeydown={(e) => onKey(e, i)}>{t.label}</button
						>
					{/each}
				</div>
			{/if}
			<div id="cpanel" role="tabpanel" aria-labelledby="ctab-{current}">
				{#if current === 'setup'}
					<SensorSetup />
				{:else}
					<ClimateOverview {admin} onsetup={() => select('setup')} />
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
		max-width: 900px;
		margin: 0 auto;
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
