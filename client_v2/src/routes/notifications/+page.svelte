<script lang="ts">
	import Inbox from '$components/notifications/Inbox.svelte';
	import Preferences from '$components/notifications/Preferences.svelte';
	import Thresholds from '$components/notifications/Thresholds.svelte';
	import Channels from '$components/notifications/Channels.svelte';
	import ServerSettings from '$components/notifications/ServerSettings.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import * as m from '$lib/paraglide/messages';

	type Tab = 'inbox' | 'preferences' | 'thresholds' | 'channels' | 'server';
	// Without sign-in everyone is in charge, as everywhere else in the app.
	let admin = $derived(!auth.enabled || auth.isAdmin);
	let tabs = $derived<{ id: Tab; label: string }[]>([
		{ id: 'inbox', label: m['notifications.tab.inbox']() },
		...(!auth.enabled || auth.authenticated
			? [{ id: 'preferences' as Tab, label: m['notifications.tab.preferences']() }]
			: []),
		{ id: 'thresholds', label: m['notifications.tab.thresholds']() },
		...(admin
			? [
					{ id: 'channels' as Tab, label: m['notifications.tab.channels']() },
					{ id: 'server' as Tab, label: m['notifications.tab.server']() }
				]
			: [])
	]);
	let current = $derived<Tab>(tabs.find((t) => t.id === page.url.searchParams.get('tab'))?.id ?? 'inbox');

	function select(id: Tab) {
		const url = new URL(page.url);
		if (id === 'inbox') url.searchParams.delete('tab');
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
		document.getElementById(`ntab-${next.id}`)?.focus();
	}
</script>

<svelte:head>
	<title>{m['documentTitle.notifications']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<h1 class="title">{m['notifications.title']()}</h1>
		<p class="desc">{m['notifications.desc']()}</p>

		{#if !auth.canRead}
			<p class="desc">{m['auth.forbidden']()}</p>
		{:else}
			<div class="tabs" role="tablist" aria-label={m['notifications.title']()}>
				{#each tabs as t, i (t.id)}
					<button
						id="ntab-{t.id}"
						role="tab"
						class="tab"
						aria-selected={current === t.id}
						aria-controls="npanel"
						tabindex={current === t.id ? 0 : -1}
						onclick={() => select(t.id)}
						onkeydown={(e) => onKey(e, i)}>{t.label}</button
					>
				{/each}
			</div>
			<div id="npanel" role="tabpanel" aria-labelledby="ntab-{current}">
				{#if current === 'inbox'}
					<Inbox />
				{:else if current === 'preferences'}
					<Preferences />
				{:else if current === 'thresholds'}
					<Thresholds />
				{:else if current === 'channels'}
					<Channels />
				{:else}
					<ServerSettings />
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
