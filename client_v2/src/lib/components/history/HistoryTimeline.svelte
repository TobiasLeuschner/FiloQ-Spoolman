<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Spool links come from spoolHref, which callers build with libraryHref() and so
	   already carry the deploy base path. */
	import type { HistoryEvent } from '$lib/api/history';
	import { actor, categoryLabel, detail, eventLabel, money, sourceLabel } from '$lib/history/format';
	import { formatDateTime } from '$lib/utils/datetime';
	import { weightAuto } from '$lib/utils/format';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		items: HistoryEvent[];
		/** Faded while the next page loads. */
		dim?: boolean;
		/** Set to name the spool on each entry: its label, and a link while it exists. */
		spoolOf?: (ev: HistoryEvent) => { label: string; href?: string };
	}

	let { items, dim = false, spoolOf }: Props = $props();
</script>

<ol class="timeline" class:dim>
	{#each items as ev (ev.id)}
		{@const spool = spoolOf?.(ev)}
		<li class="entry cat-{ev.category}">
			<span class="dot" aria-hidden="true"></span>
			<div class="body">
				<div class="line1">
					{#if spool}
						{#if spool.href}
							<a class="spool" href={spool.href}>{spool.label}</a>
						{:else}
							<span class="spool gone">{spool.label}</span>
						{/if}
					{/if}
					<span class="what">{eventLabel(ev.event_type)}</span>
					{#if detail(ev)}<span class="detail">{detail(ev)}</span>{/if}
					<time class="when" datetime={ev.date}>{formatDateTime(ev.date)}</time>
				</div>
				<div class="line2">
					<span class="badge">{categoryLabel(ev.category)}</span>
					<span class="badge src">{sourceLabel(ev.source)}</span>
					{#if actor(ev)}<span>{actor(ev)}</span>{/if}
					{#if ev.printer}<span>{m['history.printer']({ name: ev.printer })}</span>{/if}
					{#if ev.job}<span>{m['history.job']({ name: ev.job })}</span>{/if}
					{#if ev.remaining_weight != null}
						<span>{m['history.remaining']({ amount: weightAuto(ev.remaining_weight) })}</span>
					{/if}
					{#if ev.cost != null && ev.currency}<span>{money(ev.cost, ev.currency)}</span>{/if}
				</div>
				{#if ev.comment}<p class="comment">{ev.comment}</p>{/if}
			</div>
		</li>
	{/each}
</ol>

<style>
	.timeline {
		list-style: none;
		margin: 0 0 8px;
		padding: 0;
	}
	.timeline.dim {
		opacity: 0.6;
	}
	.entry {
		display: flex;
		gap: 10px;
		padding: 8px 0;
		border-bottom: 1px solid var(--border-soft);
	}
	.dot {
		flex: none;
		width: 8px;
		height: 8px;
		margin-top: 5px;
		border-radius: 50%;
		background: var(--text-faint);
	}
	.cat-consumption .dot {
		background: var(--accent);
	}
	.cat-correction .dot,
	.cat-stocktake .dot {
		background: var(--text-muted);
		box-shadow: 0 0 0 2px var(--surface) inset;
		border: 1px solid var(--text-muted);
	}
	.cat-refill .dot {
		background: var(--success);
	}
	.cat-lifecycle .dot {
		background: var(--danger);
	}
	.body {
		min-width: 0;
		flex: 1;
	}
	.line1 {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		align-items: baseline;
		font-size: 13px;
	}
	.spool {
		font-weight: 600;
		color: var(--accent-link);
		text-decoration: none;
		overflow-wrap: anywhere;
	}
	a.spool:hover {
		color: var(--accent-link-hover);
		text-decoration: underline;
	}
	.spool.gone {
		color: var(--text-muted);
		text-decoration: line-through;
	}
	.what {
		font-weight: 600;
	}
	.detail {
		color: var(--text-2);
		overflow-wrap: anywhere;
	}
	.when {
		margin-left: auto;
		font-size: 12px;
		color: var(--text-dim);
		white-space: nowrap;
	}
	.line2 {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
	}
	.badge {
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		font-size: 11px;
	}
	.comment {
		font-size: 12px;
		margin: 4px 0 0;
		color: var(--text-2);
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
</style>
