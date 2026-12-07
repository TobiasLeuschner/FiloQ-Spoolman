<script lang="ts">
	import Button from '$components/Button.svelte';
	import {
		CONDITION_NEW,
		CONDITIONS,
		type ItemAction,
		type ItemPatch,
		type StocktakeItem
	} from '$lib/api/stocktake';
	import { grams, locationLabel, signedGrams } from '$lib/stocktake/format';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		item: StocktakeItem;
		/** Whether the stocktake is open and this user may count. */
		editable: boolean;
		/** Count a pending spool, optionally with its gross weight or a condition. */
		oncount: (item: StocktakeItem, grossWeight?: number, condition?: string) => void;
		onpatch: (item: StocktakeItem, patch: ItemPatch) => void;
		onundo: (item: StocktakeItem) => void;
		/** Marks the spool counted last. */
		highlight?: boolean;
		/** Each new non-zero value puts the cursor in the weight field, for weighing
		 *  right after a scan. A counter rather than a flag, so counting the same
		 *  spool twice focuses it twice. */
		focusToken?: number;
	}

	let { item, editable, oncount, onpatch, onundo, highlight = false, focusToken = 0 }: Props = $props();

	let weightInput = $state<HTMLInputElement | null>(null);
	$effect(() => {
		if (focusToken > 0 && weightInput) {
			weightInput.scrollIntoView({ block: 'center', behavior: 'smooth' });
			weightInput.focus({ preventScroll: true });
			weightInput.select();
		}
	});

	let found = $derived(item.status === 'found');
	let missingOrPending = $derived(item.status !== 'found');
	// What can be chosen for this item at the finish, if anything.
	let actions = $derived<ItemAction[]>(
		missingOrPending ? ['keep', 'archive', 'clear_location'] : item.misplaced ? ['keep', 'move'] : []
	);
	// Counted as new and not weighed: taken to be full rather than measured.
	let newUnweighed = $derived(item.condition === CONDITION_NEW && item.measured_gross_weight === undefined);
	let canApplyWeight = $derived(found && (item.measured_gross_weight !== undefined || newUnweighed));

	function conditionChanged(value: string) {
		if (found) onpatch(item, { condition: value || null });
		else if (value) oncount(item, undefined, value);
	}

	function weightChanged(value: string) {
		const trimmed = value.trim();
		const n = trimmed === '' ? null : Number(trimmed.replace(',', '.'));
		if (n !== null && (!Number.isFinite(n) || n < 0)) return;
		if (!found) {
			if (n !== null) oncount(item, n);
			return;
		}
		onpatch(item, { gross_weight: n });
	}

	function applyWeightValue(value: string): boolean | null {
		return value === 'yes' ? true : value === 'no' ? false : null;
	}
</script>

<div
	class="item"
	id="stocktake-item-{item.id}"
	class:highlight
	class:found
	class:issue={item.misplaced || item.weight_deviates || item.status === 'missing'}
>
	<div class="main">
		<div class="name">
			{#if item.spool_id !== undefined}
				<a href={resolve(`/?sel=spool:${item.spool_id}`)} title={m['stocktake.item.openSpool']()}>
					{item.spool_label ?? `#${item.spool_id}`}
				</a>
			{:else}
				<span>{item.spool_label}</span>
				<span class="badge">{m['stocktake.item.spoolDeleted']()}</span>
			{/if}
		</div>
		<div class="badges">
			{#if item.status === 'pending'}
				<span class="badge">{m['stocktake.item.pending']()}</span>
			{:else if item.status === 'missing'}
				<span class="badge bad">{m['stocktake.item.missing']()}</span>
			{:else}
				<span class="badge good">{m['stocktake.item.found']()}</span>
			{/if}
			{#if !item.expected}
				<span class="badge warn">{m['stocktake.item.unexpected']()}</span>
			{:else if item.misplaced}
				<span class="badge warn">{m['stocktake.item.misplaced']()}</span>
			{/if}
			{#if item.weight_deviates}
				<span class="badge warn">{m['stocktake.item.deviates']()}</span>
			{/if}
			{#each item.applied as change (change)}
				<span class="badge applied">{m[`stocktake.applied.${change}` as 'stocktake.applied.moved']()}</span>
			{/each}
		</div>
		<div class="meta">
			{m['stocktake.item.expectedIn']()}: {locationLabel(item.expected_location)}
			{#if found && item.misplaced}
				→ {m['stocktake.item.foundIn']()}: <strong>{locationLabel(item.found_location)}</strong>
			{/if}
			{#if item.counted_by}· {item.counted_by}{/if}
		</div>
	</div>

	<div class="weight">
		<div class="meta">
			{m['stocktake.item.expectedWeight']()}: {grams(item.expected_weight)}
			{#if item.expected_gross_weight !== undefined}
				<span title={m['stocktake.item.grossHelp']()}>
					· {m['stocktake.item.expectedGross']({ weight: grams(item.expected_gross_weight) })}
				</span>
			{/if}
		</div>
		{#if editable}
			<label class="weigh">
				<span class="sr">{m['stocktake.item.gross']()}</span>
				<input
					bind:this={weightInput}
					class="num"
					type="number"
					inputmode="decimal"
					min="0"
					step="any"
					value={item.measured_gross_weight ?? ''}
					placeholder={m['stocktake.item.gross']()}
					title={m['stocktake.item.grossHelp']()}
					onchange={(e) => weightChanged(e.currentTarget.value)}
					onkeydown={(e) => {
						if (e.key === 'Enter') e.currentTarget.blur();
					}}
				/>
				<span class="unit">g</span>
			</label>
		{:else if item.measured_gross_weight !== undefined}
			<div class="meta">{m['stocktake.item.gross']()}: {grams(item.measured_gross_weight)}</div>
		{/if}
		{#if item.measured_weight !== undefined}
			<div class="meta">
				{newUnweighed ? m['stocktake.item.newFull']() : m['stocktake.item.measured']()}: {grams(
					item.measured_weight
				)}
				<span class:dev={item.weight_deviates}>({signedGrams(item.weight_deviation)})</span>
			</div>
		{/if}
	</div>

	<div class="extra">
		{#if editable}
			<select
				class="sel"
				value={item.condition ?? ''}
				aria-label={m['stocktake.item.condition']()}
				onchange={(e) => conditionChanged(e.currentTarget.value)}
			>
				<option value="">{m['stocktake.item.condition']()}: {m['stocktake.condition.none']()}</option>
				{#each CONDITIONS as condition (condition)}
					<option value={condition}>{m[`stocktake.condition.${condition}`]()}</option>
				{/each}
				{#if item.condition && !(CONDITIONS as readonly string[]).includes(item.condition)}
					<option value={item.condition}>{item.condition}</option>
				{/if}
			</select>
			<input
				class="text"
				type="text"
				maxlength="1024"
				value={item.note ?? ''}
				placeholder={m['stocktake.item.note']()}
				aria-label={m['stocktake.item.note']()}
				onchange={(e) => onpatch(item, { note: e.currentTarget.value || null })}
			/>
		{:else}
			{#if item.condition}
				<div class="meta">
					{m['stocktake.item.condition']()}:
					{(CONDITIONS as readonly string[]).includes(item.condition)
						? m[`stocktake.condition.${item.condition}` as 'stocktake.condition.ok']()
						: item.condition}
				</div>
			{/if}
			{#if item.note}<div class="meta">{item.note}</div>{/if}
		{/if}
	</div>

	{#if editable}
		<div class="choices">
			{#if actions.length > 0}
				<select
					class="sel"
					value={item.action ?? ''}
					aria-label={m['stocktake.finish.title']()}
					onchange={(e) => onpatch(item, { action: (e.currentTarget.value || null) as ItemAction | null })}
				>
					<option value="">{m['stocktake.action.default']()}</option>
					{#each actions as action (action)}
						<option value={action}>{m[`stocktake.action.${action}`]()}</option>
					{/each}
				</select>
			{/if}
			{#if canApplyWeight}
				<select
					class="sel"
					value={item.apply_weight === true ? 'yes' : item.apply_weight === false ? 'no' : ''}
					aria-label={m['stocktake.action.applyWeight']()}
					onchange={(e) => onpatch(item, { apply_weight: applyWeightValue(e.currentTarget.value) })}
				>
					<option value="">{m['stocktake.action.applyWeight']()}: {m['stocktake.action.default']()}</option>
					<option value="yes">{m['stocktake.action.applyWeight']()}: {m['yes']()}</option>
					<option value="no">{m['stocktake.action.applyWeight']()}: {m['no']()}</option>
				</select>
			{/if}
		</div>
		<div class="buttons">
			{#if found}
				<Button variant="ghost" onclick={() => onundo(item)}>{m['stocktake.item.undo']()}</Button>
			{:else}
				<Button variant="outline" onclick={() => oncount(item)}>{m['stocktake.item.markFound']()}</Button>
				<Button
					variant="ghost"
					title={m['stocktake.item.markNewHelp']()}
					onclick={() => oncount(item, undefined, CONDITION_NEW)}>{m['stocktake.item.markNew']()}</Button
				>
			{/if}
		</div>
	{/if}
</div>

<style>
	.item {
		display: grid;
		grid-template-columns: minmax(180px, 1.5fr) minmax(170px, 1fr) minmax(170px, 1fr) 220px 150px;
		gap: 12px;
		align-items: center;
		padding: 10px 14px;
		font-size: 12.5px;
	}
	.item.highlight {
		background: var(--accent-wash-soft);
	}
	.item.issue {
		box-shadow: inset 3px 0 0 var(--danger);
	}
	.main {
		min-width: 0;
	}
	.name {
		display: flex;
		align-items: center;
		gap: 8px;
		font-weight: 600;
		overflow: hidden;
	}
	.name a {
		color: inherit;
		text-decoration: none;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.name a:hover {
		color: var(--accent);
	}
	.badges {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin-top: 3px;
	}
	.badge {
		padding: 0 6px;
		border-radius: 999px;
		font-size: 10.5px;
		font-weight: 600;
		border: 1px solid var(--border);
		background: var(--surface-sunken);
		color: var(--text-2);
		white-space: nowrap;
	}
	.badge.good {
		color: var(--success);
		border-color: var(--success-border);
	}
	.badge.bad {
		color: var(--danger);
		border-color: color-mix(in srgb, var(--danger) 40%, transparent);
	}
	.badge.warn {
		color: var(--danger);
		border-color: color-mix(in srgb, var(--danger) 40%, transparent);
	}
	.badge.applied {
		background: transparent;
	}
	.meta {
		margin-top: 2px;
		font-size: 11.5px;
		color: var(--text-dim);
		overflow-wrap: anywhere;
	}
	.meta strong {
		color: var(--text);
	}
	.dev {
		color: var(--danger);
		font-weight: 600;
	}
	.weigh {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		margin-top: 3px;
	}
	.unit {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.extra,
	.choices {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}
	.buttons {
		display: flex;
		gap: 4px;
		justify-content: flex-end;
	}
	.num,
	.text,
	.sel {
		height: 34px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12px;
		outline: none;
		min-width: 0;
	}
	.num {
		width: 96px;
		text-align: right;
	}
	.num:focus,
	.text:focus,
	.sel:focus {
		border-color: var(--accent);
	}
	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}

	@media (max-width: 900px) {
		.item {
			grid-template-columns: 1fr 1fr;
		}
		.main {
			grid-column: 1 / -1;
		}
	}
	@media (max-width: 520px) {
		.item {
			grid-template-columns: 1fr;
		}
		.buttons {
			justify-content: flex-start;
		}
		/* 16px keeps iOS from zooming into the field. */
		.num,
		.text,
		.sel {
			height: 44px;
			font-size: 16px;
		}
	}
	@media print {
		.item {
			grid-template-columns: 2fr 1fr 1fr;
			break-inside: avoid;
		}
	}
</style>
