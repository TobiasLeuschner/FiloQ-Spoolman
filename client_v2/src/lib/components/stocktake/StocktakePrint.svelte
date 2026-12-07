<script lang="ts">
	import type { Stocktake, StocktakeItem } from '$lib/api/stocktake';
	import { CONDITIONS } from '$lib/api/stocktake';
	import { grams, locationLabel, scopeLabel, signedGrams } from '$lib/stocktake/format';
	import { formatDateTime } from '$lib/utils/datetime';
	import { settings } from '$lib/stores/settings.svelte';
	import * as m from '$lib/paraglide/messages';

	// What goes on paper. The screen view is for counting with a device in hand; on
	// paper an open stocktake is a checklist to tick off and write weights on, and a
	// finished one is a report. Only shown when printing (see the page's print CSS).

	let { stocktake }: { stocktake: Stocktake } = $props();

	let open = $derived(stocktake.status === 'open');
	let items = $derived(stocktake.items ?? []);

	interface Group {
		location: string;
		items: StocktakeItem[];
	}

	// Expected spools by where the database puts them, in the order the shelves are
	// walked; spools that turned up somewhere unexpected last, on their own.
	let groups = $derived.by<Group[]>(() => {
		const byLocation: Record<string, StocktakeItem[]> = {};
		for (const item of items.filter((i) => i.expected)) {
			const loc = item.expected_location ?? '';
			(byLocation[loc] ??= []).push(item);
		}
		return Object.keys(byLocation)
			.sort((a, b) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)))
			.map((location) => ({
				location,
				items: byLocation[location].sort((a, b) => (a.spool_id ?? 0) - (b.spool_id ?? 0))
			}));
	});
	let unexpected = $derived(items.filter((i) => !i.expected));

	function conditionText(item: StocktakeItem): string {
		if (!item.condition) return '';
		return (CONDITIONS as readonly string[]).includes(item.condition)
			? m[`stocktake.condition.${item.condition}` as 'stocktake.condition.ok']()
			: item.condition;
	}

	function remark(item: StocktakeItem): string {
		return [conditionText(item), item.note ?? ''].filter(Boolean).join(' · ');
	}

	function statusText(item: StocktakeItem): string {
		if (item.status === 'missing') return m['stocktake.item.missing']();
		if (item.status === 'pending') return m['stocktake.item.pending']();
		if (!item.expected) return m['stocktake.item.unexpected']();
		if (item.misplaced) return m['stocktake.item.misplaced']();
		return m['stocktake.item.found']();
	}

	function appliedText(item: StocktakeItem): string {
		return item.applied.map((a) => m[`stocktake.applied.${a}` as 'stocktake.applied.moved']()).join(', ');
	}
</script>

<div class="print">
	<header>
		<h1>
			{open ? m['stocktake.print.checklist']() : m['stocktake.report.title']()}: {scopeLabel(
				stocktake.locations
			)}
		</h1>
		<div class="meta">
			#{stocktake.id} ·
			{stocktake.created_by
				? m['stocktake.startedBy']({ date: formatDateTime(stocktake.created), user: stocktake.created_by })
				: m['stocktake.started']({ date: formatDateTime(stocktake.created) })}
			{#if stocktake.finished && !open}
				·
				{stocktake.finished_by
					? m['stocktake.finishedBy']({
							date: formatDateTime(stocktake.finished),
							user: stocktake.finished_by
						})
					: m['stocktake.finishedOn']({ date: formatDateTime(stocktake.finished) })}
			{/if}
			· {m['stocktake.new.tolerance']()} ±{stocktake.weight_tolerance} g
			{#if stocktake.comment}· {stocktake.comment}{/if}
		</div>
	</header>

	{#if open}
		<p class="hint">{m['stocktake.print.hint']()}</p>
		{#each groups as group (group.location)}
			<section>
				<h2>{locationLabel(group.location)} <span class="count">({group.items.length})</span></h2>
				<table>
					<thead>
						<tr>
							<th class="box"></th>
							<th class="id">#</th>
							<th>{m['stocktake.count.code']()}</th>
							<th class="num">{m['stocktake.item.expectedWeight']()}</th>
							<th class="box">{m['stocktake.item.markNew']()}</th>
							<th class="write">{m['stocktake.item.gross']()}</th>
							<th class="write wide">{m['stocktake.print.remark']()}</th>
						</tr>
					</thead>
					<tbody>
						{#each group.items as item (item.id)}
							<tr>
								<td class="box"><span class="tick">{item.status === 'found' ? '✓' : ''}</span></td>
								<td class="id">{item.spool_id ?? ''}</td>
								<td>{item.spool_label?.replace(/^#\d+\s*/, '') ?? ''}</td>
								<td class="num">{grams(item.expected_weight)}</td>
								<td class="box"><span class="tick">{item.condition === 'new' ? '✓' : ''}</span></td>
								<td class="write">
									{item.measured_gross_weight !== undefined ? grams(item.measured_gross_weight) : ''}
								</td>
								<td class="write wide">{remark(item)}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</section>
		{/each}
		<section>
			<h2>{m['stocktake.print.extra']()}</h2>
			<p class="hint">{m['stocktake.print.extraHint']()}</p>
			<table>
				<thead>
					<tr>
						<th class="id">#</th>
						<th>{m['stocktake.count.code']()}</th>
						<th class="write">{m['stocktake.item.foundIn']()}</th>
						<th class="write">{m['stocktake.item.gross']()}</th>
						<th class="write wide">{m['stocktake.print.remark']()}</th>
					</tr>
				</thead>
				<tbody>
					{#each unexpected as item (item.id)}
						<tr>
							<td class="id">{item.spool_id ?? ''}</td>
							<td>{item.spool_label?.replace(/^#\d+\s*/, '') ?? ''}</td>
							<td class="write">{locationLabel(item.found_location)}</td>
							<td class="write">
								{item.measured_gross_weight !== undefined ? grams(item.measured_gross_weight) : ''}
							</td>
							<td class="write wide">{remark(item)}</td>
						</tr>
					{/each}
					{#each [0, 1, 2, 3, 4] as blank (blank)}
						<tr class="blank">
							<td class="id"></td>
							<td></td>
							<td class="write"></td>
							<td class="write"></td>
							<td class="write wide"></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</section>
	{:else}
		<table class="summary">
			<tbody>
				<tr>
					<th>{m['stocktake.summary.expected']()}</th>
					<td>{stocktake.summary.expected}</td>
					<th>{m['stocktake.summary.found']()}</th>
					<td>{stocktake.summary.found}</td>
					<th>{m['stocktake.summary.missing']()}</th>
					<td>{stocktake.summary.missing}</td>
					<th>{m['stocktake.summary.misplaced']()}</th>
					<td>{stocktake.summary.misplaced}</td>
				</tr>
				<tr>
					<th>{m['stocktake.summary.unexpected']()}</th>
					<td>{stocktake.summary.unexpected}</td>
					<th>{m['stocktake.summary.deviations']()}</th>
					<td>{stocktake.summary.weight_deviations}</td>
					<th>{m['stocktake.summary.foundWeight']()}</th>
					<td>{grams(stocktake.summary.found_weight)} / {grams(stocktake.summary.expected_weight)}</td>
					<th>{m['stocktake.summary.foundValue']()}</th>
					<td>
						{settings.formatPrice(stocktake.summary.found_value)} /
						{settings.formatPrice(stocktake.summary.expected_value)}
					</td>
				</tr>
			</tbody>
		</table>
		<table>
			<thead>
				<tr>
					<th class="id">#</th>
					<th>{m['stocktake.count.code']()}</th>
					<th>{m['stocktake.print.status']()}</th>
					<th>{m['stocktake.item.expectedIn']()}</th>
					<th>{m['stocktake.item.foundIn']()}</th>
					<th class="num">{m['stocktake.item.expectedWeight']()}</th>
					<th class="num">{m['stocktake.item.measured']()}</th>
					<th class="num">{m['stocktake.item.deviation']()}</th>
					<th>{m['stocktake.print.remark']()}</th>
					<th>{m['stocktake.report.applied']()}</th>
				</tr>
			</thead>
			<tbody>
				{#each [...groups.flatMap((g) => g.items), ...unexpected] as item (item.id)}
					<tr class:issue={item.status !== 'found' || item.misplaced || item.weight_deviates}>
						<td class="id">{item.spool_id ?? ''}</td>
						<td>{item.spool_label?.replace(/^#\d+\s*/, '') ?? ''}</td>
						<td>{statusText(item)}</td>
						<td>{locationLabel(item.expected_location)}</td>
						<td>{item.status === 'found' ? locationLabel(item.found_location) : '—'}</td>
						<td class="num">{grams(item.expected_weight)}</td>
						<td class="num">{item.measured_weight !== undefined ? grams(item.measured_weight) : ''}</td>
						<td class="num"
							>{item.weight_deviation !== undefined ? signedGrams(item.weight_deviation) : ''}</td
						>
						<td>{remark(item)}</td>
						<td>{appliedText(item)}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	{/if}

	<footer class="sign">
		<span>{m['stocktake.print.countedBy']()}: ____________________</span>
		<span>{m['stocktake.print.date']()}: ____________</span>
	</footer>
</div>

<style>
	.print {
		color: #000;
		font-family: var(--font-sans, sans-serif);
		font-size: 9.5pt;
	}
	h1 {
		margin: 0;
		font-size: 14pt;
	}
	h2 {
		margin: 14pt 0 4pt;
		font-size: 11pt;
		break-after: avoid;
	}
	.count {
		font-weight: 400;
		color: #555;
	}
	.meta,
	.hint {
		margin: 2pt 0 0;
		font-size: 8.5pt;
		color: #444;
	}
	section {
		break-inside: auto;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		margin-top: 4pt;
	}
	thead {
		display: table-header-group;
	}
	tr {
		break-inside: avoid;
	}
	th,
	td {
		border: 0.5pt solid #999;
		padding: 3pt 4pt;
		text-align: left;
		vertical-align: middle;
	}
	th {
		font-size: 8pt;
		font-weight: 600;
		background: #eee;
	}
	td {
		height: 16pt;
	}
	.box {
		width: 18pt;
		text-align: center;
	}
	.tick {
		display: inline-block;
		width: 10pt;
		height: 10pt;
		line-height: 10pt;
		border: 0.8pt solid #000;
		font-size: 9pt;
	}
	.id {
		width: 26pt;
		font-variant-numeric: tabular-nums;
	}
	.num {
		width: 52pt;
		text-align: right;
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
	}
	.write {
		width: 70pt;
	}
	.write.wide {
		width: 130pt;
	}
	.blank td {
		height: 20pt;
	}
	tr.issue td {
		font-weight: 600;
	}
	.summary {
		margin: 8pt 0 10pt;
	}
	.summary th {
		width: auto;
	}
	.summary td {
		font-variant-numeric: tabular-nums;
	}
	.sign {
		display: flex;
		gap: 30pt;
		margin-top: 18pt;
		font-size: 9pt;
	}
</style>
