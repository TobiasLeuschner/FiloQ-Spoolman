<script lang="ts">
	// A vertical bar chart for one measure over periods. Hand-drawn SVG: the bundle has no
	// chart library, and the few charts here do not justify one. A previous-period
	// comparison is a separate figure, never a second axis.

	export interface Bar {
		label: string;
		value: number;
		/** Tooltip text; defaults to "label: value". */
		tooltip?: string;
	}

	let {
		bars,
		format,
		ariaLabel,
		height = 180
	}: { bars: Bar[]; format: (v: number) => string; ariaLabel: string; height?: number } = $props();

	// Drawn at the container's real width, so text stays at its stated size at any width.
	let clientWidth = $state(640);
	let W = $derived(Math.max(240, clientWidth));
	const PAD_L = 52;
	const PAD_R = 8;
	const PAD_T = 10;
	const PAD_B = 22;
	const GAP = 2;

	let hovered = $state<number | null>(null);

	let max = $derived(Math.max(0, ...bars.map((b) => b.value)));
	let niceMax = $derived(nice(max));
	let plotW = $derived(W - PAD_L - PAD_R);
	let plotH = $derived(height - PAD_T - PAD_B);
	let slot = $derived(bars.length ? plotW / bars.length : plotW);
	let barW = $derived(Math.max(1, Math.min(48, slot - GAP)));
	// Label at most ~8 periods along the axis, evenly.
	let labelEvery = $derived(Math.max(1, Math.ceil(bars.length / Math.max(2, Math.floor(plotW / 72)))));

	function nice(v: number): number {
		if (v <= 0) return 1;
		const exp = Math.pow(10, Math.floor(Math.log10(v)));
		for (const f of [1, 2, 2.5, 5, 10]) if (f * exp >= v) return f * exp;
		return 10 * exp;
	}
	function y(v: number): number {
		return PAD_T + plotH - (v / niceMax) * plotH;
	}
	/** A bar with rounded top corners only, anchored to the baseline. */
	function barPath(x: number, top: number, w: number, bottom: number): string {
		const r = Math.min(4, w / 2, Math.max(0, bottom - top));
		return `M${x},${bottom}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${bottom}Z`;
	}
</script>

<div class="chart" role="figure" aria-label={ariaLabel} bind:clientWidth>
	<svg viewBox="0 0 {W} {height}" aria-hidden="true" onmouseleave={() => (hovered = null)}>
		{#each [0, 0.5, 1] as f (f)}
			<line
				class="grid"
				class:base={f === 0}
				x1={PAD_L}
				x2={W - PAD_R}
				y1={y(niceMax * f)}
				y2={y(niceMax * f)}
			/>
			<text class="tick" x={PAD_L - 6} y={y(niceMax * f) + 3} text-anchor="end">{format(niceMax * f)}</text>
		{/each}
		{#each bars as bar, i (i)}
			{@const x = PAD_L + i * slot + (slot - barW) / 2}
			{#if bar.value > 0}
				<path
					class="bar"
					class:dim={hovered !== null && hovered !== i}
					d={barPath(x, y(bar.value), barW, y(0))}
				/>
			{/if}
			{#if i % labelEvery === 0}
				<text class="tick" x={x + barW / 2} y={height - 6} text-anchor="middle">{bar.label}</text>
			{/if}
			<!-- Hit target: the whole column, taller and wider than the bar. -->
			<rect
				class="hit"
				x={PAD_L + i * slot}
				y={PAD_T}
				width={slot}
				height={plotH}
				role="presentation"
				onmouseenter={() => (hovered = i)}
			/>
		{/each}
	</svg>
	{#if hovered !== null && bars[hovered]}
		{@const b = bars[hovered]}
		<div
			class="tip"
			style:left="{((PAD_L + hovered * slot + slot / 2) / W) * 100}%"
			style:top="{(y(b.value) / height) * 100}%"
		>
			{b.tooltip ?? `${b.label}: ${format(b.value)}`}
		</div>
	{/if}
</div>

<style>
	.chart {
		position: relative;
	}
	svg {
		width: 100%;
		height: auto;
		display: block;
	}
	.grid {
		stroke: var(--border-soft);
	}
	.grid.base {
		stroke: var(--border);
	}
	.tick {
		font-size: 10px;
		fill: var(--text-dim);
	}
	.bar {
		fill: var(--series-1);
		transition: opacity 0.1s;
	}
	.bar.dim {
		opacity: 0.45;
	}
	.hit {
		fill: transparent;
	}
	.tip {
		position: absolute;
		transform: translate(-50%, calc(-100% - 6px));
		pointer-events: none;
		background: var(--surface-raised);
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
		padding: 4px 8px;
		font-size: 12px;
		color: var(--text);
		white-space: nowrap;
		box-shadow: 0 2px 8px rgb(0 0 0 / 0.25);
	}
	@media (prefers-reduced-motion: reduce) {
		.bar {
			transition: none;
		}
	}
</style>
