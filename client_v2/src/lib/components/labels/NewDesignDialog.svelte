<script lang="ts">
	// Picker shown by "New": the default colour design, or a ready-made black and
	// white design for one of the common thermal label sizes. Each choice shows a
	// live preview of the design it creates, drawn by the same canvas as the editor.
	import X from '@lucide/svelte/icons/x';
	import * as m from '$lib/paraglide/messages';
	import LabelCanvas from './LabelCanvas.svelte';
	import { newDesign, type LabelDesign } from '$lib/labels/types';
	import type { LabelBinding } from '$lib/labels/template';
	import {
		LOCATION_PRESETS,
		SAMPLE_BINDING,
		SAMPLE_LOCATION_BINDING,
		THERMAL_PRESETS,
		presetDesign,
		type LabelPreset
	} from '$lib/labels/presets';

	interface Props {
		open: boolean;
		/** Called with the chosen preset, or `null` for the default design. */
		onpick: (preset: LabelPreset | null) => void;
		onclose: () => void;
	}

	let { open, onpick, onclose }: Props = $props();

	/** Preview tiles are this wide; labels scale to fit, keeping their proportions. */
	const TILE_W = 150;
	const TILE_H = 80;

	const defaultPreview = newDesign('preview-default');
	const tiles = (list: LabelPreset[]) =>
		list.map((p) => ({ preset: p, design: presetDesign(`preview-${p.id}`, p, '') }));
	const presets = tiles(THERMAL_PRESETS);
	const locationPresets = tiles(LOCATION_PRESETS);

	function fit(d: LabelDesign): number {
		return Math.min(TILE_W / d.label.w, TILE_H / d.label.h);
	}

	let dialog = $state<HTMLDivElement | null>(null);
	let opener: HTMLElement | null = null;
	$effect(() => {
		if (open) {
			opener ??= document.activeElement as HTMLElement | null;
			dialog?.focus();
		} else if (opener) {
			opener.focus();
			opener = null;
		}
	});
</script>

<svelte:window
	onkeydown={(e) => {
		if (open && e.key === 'Escape') onclose();
	}}
/>

{#snippet presetGrid(
	list: { preset: LabelPreset; design: LabelDesign }[],
	binding: LabelBinding,
	labelledby: string
)}
	<div class="grid" role="group" aria-labelledby={labelledby}>
		{#each list as { preset, design } (preset.id)}
			<button class="tile" onclick={() => onpick(preset)}>
				<div class="preview">
					<LabelCanvas {design} {binding} pxPerMm={fit(design)} />
				</div>
				<span class="name">{preset.w} × {preset.h} mm</span>
				{#if preset.note}<span class="note">{preset.note}</span>{/if}
			</button>
		{/each}
	</div>
{/snippet}

{#if open}
	<div class="overlay">
		<button class="backdrop" tabindex="-1" aria-hidden="true" onclick={onclose}></button>
		<div
			class="dialog"
			role="dialog"
			aria-modal="true"
			aria-labelledby="new-design-title"
			tabindex="-1"
			bind:this={dialog}
		>
			<div class="head">
				<span class="title" id="new-design-title">{m['labels.newTitle']()}</span>
				<button class="x" onclick={onclose} aria-label={m['buttons.close']()}><X size={16} /></button>
			</div>
			<div class="body">
				<div class="grid">
					<button class="tile" onclick={() => onpick(null)}>
						<div class="preview">
							<LabelCanvas design={defaultPreview} binding={SAMPLE_BINDING} pxPerMm={fit(defaultPreview)} />
						</div>
						<span class="name">{m['labels.presetDefault']()}</span>
						<span class="note">{m['labels.presetDefaultHint']()}</span>
					</button>
				</div>

				<div class="section" id="preset-thermal">{m['labels.presetThermal']()}</div>
				<p class="hint">{m['labels.presetThermalHint']()}</p>
				{@render presetGrid(presets, SAMPLE_BINDING, 'preset-thermal')}

				<div class="section" id="preset-location">{m['labels.presetLocation']()}</div>
				<p class="hint">{m['labels.presetLocationHint']()}</p>
				{@render presetGrid(locationPresets, SAMPLE_LOCATION_BINDING, 'preset-location')}
			</div>
		</div>
	</div>
{/if}

<style>
	.overlay {
		position: fixed;
		inset: 0;
		background: rgba(0, 0, 0, 0.6);
		z-index: 60;
		display: flex;
		align-items: flex-start;
		justify-content: center;
		padding: 6vh 16px 16px;
	}
	.backdrop {
		position: fixed;
		inset: 0;
		border: none;
		margin: 0;
		padding: 0;
		background: transparent;
		cursor: default;
	}
	.dialog {
		position: relative;
		z-index: 1;
		width: 760px;
		max-width: 100%;
		max-height: 88vh;
		display: flex;
		flex-direction: column;
		background: var(--bg);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-xl);
		box-shadow: 0 20px 60px rgba(0, 0, 0, 0.6);
		overflow: hidden;
	}
	.head {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 16px 20px 0;
	}
	.title {
		font-weight: 700;
		font-size: 15px;
	}
	.x {
		margin-left: auto;
		color: var(--text-dim);
		cursor: pointer;
		padding: 4px 8px;
		background: none;
		border: none;
		display: inline-flex;
	}
	.x:hover {
		color: var(--text);
	}
	.body {
		padding: 14px 20px 20px;
		overflow-y: auto;
	}
	.section {
		margin-top: 18px;
		font-size: 13px;
		font-weight: 600;
	}
	.hint {
		margin: 4px 0 10px;
		font-size: 12px;
		line-height: 1.4;
		color: var(--text-dim);
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
		gap: 10px;
	}
	.tile {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 4px;
		padding: 10px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		border-radius: 8px;
		color: var(--text);
		font-family: inherit;
		cursor: pointer;
	}
	.tile:hover,
	.tile:focus-visible {
		border-color: var(--accent);
	}
	.preview {
		height: 84px;
		display: flex;
		align-items: center;
		justify-content: center;
		pointer-events: none;
	}
	.name {
		font-size: 12.5px;
		font-weight: 600;
	}
	.note {
		font-size: 11px;
		color: var(--text-dim);
		text-align: center;
	}
</style>
