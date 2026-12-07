<script lang="ts">
	import { listDue } from '$lib/api/stocktake';
	import { isAbortError } from '$lib/api/http';
	import { resolve } from '$app/paths';
	import ClipboardCheck from '@lucide/svelte/icons/clipboard-check';
	import * as m from '$lib/paraglide/messages';

	// A one-line reminder that some location is due for a stocktake. Shows nothing
	// when none is, or when reminders are off (an interval of 0 is never due), so
	// someone who doesn't use stocktakes never sees it.

	let dueCount = $state(0);

	$effect(() => {
		const controller = new AbortController();
		listDue(controller.signal)
			.then((rows) => (dueCount = rows.filter((r) => r.due && r.open_stocktake_id === null).length))
			.catch((e) => {
				if (!isAbortError(e, controller.signal)) console.error('Failed to load stocktake due dates', e);
			});
		return () => controller.abort();
	});
</script>

{#if dueCount > 0}
	<a class="banner" href={resolve('/stocktake')}>
		<ClipboardCheck size={15} />
		<span>{m['stocktake.dueBanner']({ count: dueCount })}</span>
		<span class="link">{m['stocktake.dueBannerLink']()} →</span>
	</a>
{/if}

<style>
	.banner {
		display: flex;
		align-items: center;
		gap: 8px;
		margin-bottom: 12px;
		padding: 9px 12px;
		border: 1px solid var(--accent-border);
		border-radius: var(--radius);
		background: var(--accent-wash);
		color: var(--text);
		font-size: 12.5px;
		text-decoration: none;
	}
	.link {
		margin-left: auto;
		color: var(--accent);
		font-weight: 600;
		white-space: nowrap;
	}
	.banner:hover .link {
		text-decoration: underline;
	}
</style>
