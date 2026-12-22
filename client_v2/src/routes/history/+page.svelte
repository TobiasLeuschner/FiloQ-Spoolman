<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   The export href is an API URL built from API_BASE, not an app route. */
	import Card from '$components/Card.svelte';
	import Pagination from '$components/Pagination.svelte';
	import HistoryFilters from '$components/history/HistoryFilters.svelte';
	import HistoryTimeline from '$components/history/HistoryTimeline.svelte';
	import Download from '@lucide/svelte/icons/download';
	import {
		exportAllUrl,
		fetchAllHistory,
		type HistoryEvent,
		type HistoryFilters as Filters
	} from '$lib/api/history';
	import { isAbortError } from '$lib/api/http';
	import { dayStart } from '$lib/history/format';
	import { libraryHref } from '$lib/library/params';
	import * as m from '$lib/paraglide/messages';

	// The history of all spools in one list, newest first. Each entry names its spool (the
	// server sends the name) and links to it while the spool exists.

	let category = $state('');
	let source = $state('');
	let dateFrom = $state('');
	let dateTo = $state('');
	let pageNo = $state(1);
	let pageSize = $state(50);

	let items = $state<HistoryEvent[]>([]);
	let total = $state(0);
	let loading = $state(true);
	let failed = $state(false);

	let filters = $derived<Filters>({
		category,
		source,
		date_from: dayStart(dateFrom),
		// The "to" day is meant inclusively; the API's bound is exclusive.
		date_to: dayStart(dateTo, 1)
	});
	let filtered = $derived(Boolean(category || source || dateFrom || dateTo));

	$effect(() => {
		const f = filters;
		const limit = pageSize;
		const offset = (pageNo - 1) * pageSize;
		const ctl = new AbortController();
		loading = true;
		failed = false;
		fetchAllHistory(f, limit, offset, ctl.signal)
			.then((page) => {
				items = page.items;
				total = page.total;
				loading = false;
			})
			.catch((e) => {
				if (isAbortError(e, ctl.signal)) return;
				console.error('Failed to load the history', e);
				failed = true;
				loading = false;
			});
		return () => ctl.abort();
	});

	function spoolOf(ev: HistoryEvent): { label: string; href?: string } {
		if (ev.spool_id == null) return { label: ev.spool_label || m['historyPage.deletedSpool']() };
		return { label: ev.spool_label || `#${ev.spool_id}`, href: libraryHref('spool', String(ev.spool_id)) };
	}
</script>

<svelte:head>
	<title>{m['documentTitle.history']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<div class="head">
			<div>
				<div class="title">{m['historyPage.header']()}</div>
				<p class="desc">{m['historyPage.desc']()}</p>
			</div>
			<a class="link" href={exportAllUrl(filters)} download>
				<Download size={13} />
				{m['history.exportCsv']()}
			</a>
		</div>

		<HistoryFilters bind:category bind:source bind:dateFrom bind:dateTo onchange={() => (pageNo = 1)} />

		<Card>
			<div class="list">
				{#if failed}
					<p class="empty" role="alert">{m['history.loadFailed']()}</p>
				{:else if loading && items.length === 0}
					<p class="empty" aria-busy="true">{m['history.loading']()}</p>
				{:else if items.length === 0}
					<p class="empty">{filtered ? m['history.emptyFiltered']() : m['history.empty']()}</p>
				{:else}
					<HistoryTimeline {items} dim={loading} {spoolOf} />
				{/if}
			</div>
		</Card>

		{#if total > 0}
			<div class="pager">
				<Pagination
					page={pageNo}
					{pageSize}
					{total}
					unit={m['history.unit']()}
					onpage={(p) => (pageNo = p)}
					onpagesize={(size) => {
						pageSize = size;
						pageNo = 1;
					}}
				/>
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
	.head {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 12px;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
	}
	.desc {
		margin: 3px 0 14px;
		font-size: 12px;
		color: var(--text-dim);
	}
	.link {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		font-size: 12px;
		color: var(--accent-link);
		text-decoration: none;
		white-space: nowrap;
	}
	.link:hover {
		color: var(--accent-link-hover);
	}
	.list {
		padding: 4px 14px;
	}
	.empty {
		font-size: 12.5px;
		color: var(--text-dim);
		margin: 12px 0;
	}
	.pager {
		margin-top: 12px;
	}
</style>
