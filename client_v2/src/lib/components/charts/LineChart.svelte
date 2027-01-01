<script lang="ts">
	// A single-series line over periods, with a crosshair and tooltip. Null values are gaps:
	// periods the data does not cover are left blank rather than guessed.

	export interface LinePoint {
		label: string;
		value: number | null;
		tooltip?: string;
	}

	let {
		points,
		format,
		ariaLabel,
		height = 180,
		threshold = null
	}: {
		points: LinePoint[];
		format: (v: number) => string;
		ariaLabel: string;
		height?: number;
		/** A limit drawn as a dashed line, e.g. the humidity a place should stay below. */
		threshold?: number | null;
	} = $props();

	// Drawn at the container's real width, so text stays at its stated size at any width.
	let clientWidth = $state(640);
	let W = $derived(Math.max(240, clientWidth));
	const PAD_L = 52;
	const PAD_R = 10;
	const PAD_T = 10;
	const PAD_B = 22;

	let hovered = $state<number | null>(null);
	let svgEl = $state<SVGSVGElement>();

	let values = $derived(points.map((p) => p.value).filter((v): v is number => v !== null));
	let max = $derived(nice(Math.max(0, ...values, threshold ?? 0)));
	let plotW = $derived(W - PAD_L - PAD_R);
	let plotH = $derived(height - PAD_T - PAD_B);
	let labelEvery = $derived(Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(plotW / 72)))));

	function nice(v: number): number {
		if (v <= 0) return 1;
		const exp = Math.pow(10, Math.floor(Math.log10(v)));
		for (const f of [1, 2, 2.5, 5, 10]) if (f * exp >= v) return f * exp;
		return 10 * exp;
	}
	function x(i: number): number {
		return points.length <= 1 ? PAD_L + plotW / 2 : PAD_L + (i / (points.length - 1)) * plotW;
	}
	function y(v: number): number {
		return PAD_T + plotH - (v / max) * plotH;
	}

	let path = $derived.by(() => {
		let d = '';
		let pen = false;
		points.forEach((p, i) => {
			if (p.value === null) {
				pen = false;
				return;
			}
			d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`;
			pen = true;
		});
		return d;
	});

	function onMove(e: PointerEvent) {
		if (!svgEl || points.length === 0) return;
		const rect = svgEl.getBoundingClientRect();
		const px = ((e.clientX - rect.left) / rect.width) * W;
		const i = points.length <= 1 ? 0 : Math.round(((px - PAD_L) / plotW) * (points.length - 1));
		hovered = Math.max(0, Math.min(points.length - 1, i));
	}
</script>

<div class="chart" role="figure" aria-label={ariaLabel} bind:clientWidth>
	<svg
		bind:this={svgEl}
		viewBox="0 0 {W} {height}"
		aria-hidden="true"
		onpointermove={onMove}
		onpointerleave={() => (hovered = null)}
	>
		{#each [0, 0.5, 1] as f (f)}
			<line class="grid" class:base={f === 0} x1={PAD_L} x2={W - PAD_R} y1={y(max * f)} y2={y(max * f)} />
			<text class="tick" x={PAD_L - 6} y={y(max * f) + 3} text-anchor="end">{format(max * f)}</text>
		{/each}
		{#each points as p, i (i)}
			{#if i % labelEvery === 0}
				<text class="tick" x={x(i)} y={height - 6} text-anchor="middle">{p.label}</text>
			{/if}
		{/each}
		{#if threshold !== null}
			<line class="limit" x1={PAD_L} x2={W - PAD_R} y1={y(threshold)} y2={y(threshold)} />
		{/if}
		<path class="line" d={path} />
		<!-- A value with no neighbour draws no line, so it gets a dot of its own. -->
		{#each points as p, i (i)}
			{#if p.value !== null && (points[i - 1]?.value ?? null) === null && (points[i + 1]?.value ?? null) === null}
				<circle class="dot" cx={x(i)} cy={y(p.value)} r="4" />
			{/if}
		{/each}
		{#if hovered !== null}
			{@const p = points[hovered]}
			<line class="cross" x1={x(hovered)} x2={x(hovered)} y1={PAD_T} y2={PAD_T + plotH} />
			{#if p.value !== null}
				<circle class="dot" cx={x(hovered)} cy={y(p.value)} r="4" />
			{/if}
		{/if}
		<rect class="hit" x={PAD_L} y={PAD_T} width={plotW} height={plotH} />
	</svg>
	{#if hovered !== null && points[hovered]}
		{@const p = points[hovered]}
		<div class="tip" style:left="{(x(hovered) / W) * 100}%">
			{p.tooltip ?? `${p.label}: ${p.value === null ? '—' : format(p.value)}`}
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
		touch-action: pan-y;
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
	.line {
		fill: none;
		stroke: var(--series-1);
		stroke-width: 2;
		stroke-linejoin: round;
		stroke-linecap: round;
	}
	.limit {
		stroke: var(--danger);
		stroke-dasharray: 5 4;
		opacity: 0.8;
	}
	.cross {
		stroke: var(--text-faint);
		stroke-dasharray: 3 3;
	}
	.dot {
		fill: var(--series-1);
		stroke: var(--surface);
		stroke-width: 2;
	}
	.hit {
		fill: transparent;
	}
	.tip {
		position: absolute;
		top: 0;
		transform: translate(-50%, -100%);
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
</style>
