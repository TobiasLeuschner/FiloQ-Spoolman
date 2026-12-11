<script lang="ts">
	import { goto } from '$app/navigation';
	import { getLocationById } from '$lib/api/locations';
	import { HttpError } from '$lib/api/http';
	import { locationHref } from '$lib/library/params';
	import * as m from '$lib/paraglide/messages';
	import type { PageProps } from './$types';

	// Resolved here rather than in load(): the layout only renders this page once
	// the user is signed in, so the lookup never runs into a login wall.
	let { data }: PageProps = $props();
	let failed = $state<'unknown' | 'error' | null>(null);

	$effect(() => {
		const id = data.id;
		const ac = new AbortController();
		failed = null;
		if (!Number.isSafeInteger(id)) {
			failed = 'unknown';
			return;
		}
		getLocationById(id, ac.signal)
			// locationHref is built on `resolve('/')`, so the base path is already applied.
			// eslint-disable-next-line svelte/no-navigation-without-resolve
			.then((location) => goto(locationHref(location.name), { replaceState: true }))
			.catch((e: unknown) => {
				if (ac.signal.aborted) return;
				failed = e instanceof HttpError && e.status === 404 ? 'unknown' : 'error';
			});
		return () => ac.abort();
	});
</script>

<div class="wrap">
	{#if failed === 'unknown'}
		<p>{m['labels.locationUnknown']({ id: String(data.id) })}</p>
	{:else if failed === 'error'}
		<p>{m['labels.locationLoadFailed']()}</p>
	{:else}
		<p>{m['auth.loading']()}…</p>
	{/if}
</div>

<style>
	.wrap {
		padding: 32px;
		color: var(--text-dim);
	}
</style>
