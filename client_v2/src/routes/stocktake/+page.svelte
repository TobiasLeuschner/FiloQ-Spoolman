<script lang="ts">
	import StocktakeOverview from '$components/stocktake/StocktakeOverview.svelte';
	import StocktakeSession from '$components/stocktake/StocktakeSession.svelte';
	import { page } from '$app/state';
	import * as m from '$lib/paraglide/messages';

	// One route for both views: `/stocktake` lists locations and past stocktakes, and
	// `/stocktake?id=3` is one stocktake. A query parameter rather than a path segment,
	// so the route prerenders like every other one in this SPA.
	let id = $derived.by(() => {
		const raw = page.url.searchParams.get('id');
		const n = raw === null ? NaN : Number(raw);
		return Number.isSafeInteger(n) && n > 0 ? n : null;
	});
</script>

<svelte:head>
	<title>{m['documentTitle.stocktake']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		{#if id === null}
			<div class="title">{m['stocktake.header']()}</div>
			<p class="desc">{m['stocktake.desc']()}</p>
			<StocktakeOverview />
		{:else}
			{#key id}
				<StocktakeSession {id} />
			{/key}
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
		max-width: 1100px;
		margin: 0 auto;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
	}
	.desc {
		margin: 3px 0 0;
		font-size: 12px;
		color: var(--text-dim);
	}
	@media (max-width: 640px) {
		.page {
			padding: 16px 12px 40px;
		}
	}
	@media print {
		.page {
			padding: 0;
		}
	}
</style>
