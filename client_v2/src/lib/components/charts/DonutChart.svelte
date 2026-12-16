<script lang="ts">
	// Shares of a whole as a donut with a legend beside it. Colors follow the slice's
	// position in the caller's (stable) order, at most eight, the rest folded into "Other"
	// by the caller. Identity is never color alone: the legend names every slice.

	export interface Slice {
		key: string;
		label: string;
		value: number;
		/** Text after the label in the legend, e.g. the amount and share. */
		detail?: string;
		/** Use the neutral "Other" color. */
		other?: boolean;
	}

	let { slices, ariaLabel, center }: { slices: Slice[]; ariaLabel: string; center?: string } = $props();

	const R = 60;
	const STROKE = 22;
	const C = 2 * Math.PI * R;
	// A 2px surface gap between slices.
	const GAP = 2;

	let hovered = $state<string | null>(null);
	let total = $derived(slices.reduce((s, x) => s + Math.max(0, x.value), 0));

	let arcs = $derived.by(() => {
		let offset = 0;
		let colorIndex = 0;
		return slices.map((s) => {
			const len = total > 0 ? (Math.max(0, s.value) / total) * C : 0;
			const color = s.other ? 'var(--series-other)' : `var(--series-${(colorIndex++ % 8) + 1})`;
			const arc = {
				...s,
				color,
				dash: `${Math.max(0, len - (slices.length > 1 ? GAP : 0))} ${C}`,
				offset: -offset
			};
			offset += len;
			return arc;
		});
	});
</script>

<div class="donut" role="figure" aria-label={ariaLabel}>
	<svg viewBox="0 0 160 160" aria-hidden="true">
		<g transform="rotate(-90 80 80)">
			{#each arcs as a (a.key)}
				<circle
					cx="80"
					cy="80"
					r={R}
					fill="none"
					stroke={a.color}
					stroke-width={hovered === a.key ? STROKE + 4 : STROKE}
					stroke-dasharray={a.dash}
					stroke-dashoffset={a.offset}
					class:dim={hovered !== null && hovered !== a.key}
					role="presentation"
					onmouseenter={() => (hovered = a.key)}
					onmouseleave={() => (hovered = null)}
				/>
			{/each}
		</g>
		{#if center}
			<text x="80" y="84" text-anchor="middle" class="center">{center}</text>
		{/if}
	</svg>
	<ul class="legend">
		{#each arcs as a (a.key)}
			<li
				class:dim={hovered !== null && hovered !== a.key}
				onmouseenter={() => (hovered = a.key)}
				onmouseleave={() => (hovered = null)}
			>
				<span class="key" style:background={a.color}></span>
				<span class="name">{a.label}</span>
				{#if a.detail}<span class="detail">{a.detail}</span>{/if}
			</li>
		{/each}
	</ul>
</div>

<style>
	.donut {
		display: flex;
		gap: 18px;
		align-items: center;
		flex-wrap: wrap;
	}
	svg {
		width: 150px;
		height: 150px;
		flex: none;
	}
	circle {
		transition:
			opacity 0.1s,
			stroke-width 0.1s;
	}
	.dim {
		opacity: 0.45;
	}
	.center {
		font-size: 14px;
		font-weight: 600;
		fill: var(--text);
	}
	.legend {
		list-style: none;
		margin: 0;
		padding: 0;
		flex: 1 1 180px;
		max-width: 420px;
		min-width: 0;
		font-size: 12.5px;
	}
	.legend li {
		display: flex;
		align-items: baseline;
		gap: 8px;
		padding: 3px 0;
	}
	.key {
		flex: none;
		width: 10px;
		height: 10px;
		border-radius: 2px;
		align-self: center;
	}
	.name {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.detail {
		margin-left: auto;
		color: var(--text-muted);
		white-space: nowrap;
		font-variant-numeric: tabular-nums;
	}
	@media (prefers-reduced-motion: reduce) {
		circle {
			transition: none;
		}
	}
</style>
