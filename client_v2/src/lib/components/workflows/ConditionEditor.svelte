<script lang="ts">
	// A condition tree: groups (all / any, optionally negated) of comparisons and formulas.
	// Recursive: a group draws its items with this component again.
	import Plus from '@lucide/svelte/icons/plus';
	import Trash from '@lucide/svelte/icons/trash-2';
	import TemplateInput from './TemplateInput.svelte';
	import Self from './ConditionEditor.svelte';
	import type { CompareCondition, Condition, GroupCondition, Operand } from '$lib/api/workflows';
	import { editor, variables as variablesOf } from '$lib/workflows/context';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		condition: Condition;
		stepId: string | null;
		depth?: number;
		onchange: (c: Condition) => void;
		onremove?: () => void;
	}
	let { condition, stepId, depth = 0, onchange, onremove }: Props = $props();
	const ctx = editor();
	let ro = $derived(ctx.readonly);

	// The type of the left side, as far as the variables tell, to offer the fitting operators.
	let leftType = $derived.by(() => {
		if (condition.type !== 'compare') return 'any';
		const left = condition.left;
		return variablesOf(ctx, stepId).find((v) => v.path === left)?.type ?? 'any';
	});
	let operators = $derived(
		ctx.catalog.operators.filter(
			(o) =>
				o.id !== 'expression' &&
				(leftType === 'any' ||
					o.types.includes('any') ||
					o.types.includes(leftType) ||
					(leftType === 'choice' && o.types.includes('text')))
		)
	);
	let operator = $derived(
		condition.type === 'compare' ? ctx.catalog.operators.find((o) => o.id === condition.op) : undefined
	);

	function group(g: GroupCondition, patch: Partial<GroupCondition>) {
		onchange({ ...g, ...patch });
	}
	function compare(c: CompareCondition, patch: Partial<CompareCondition>) {
		onchange({ ...c, ...patch });
	}
	function operandText(o: Operand | undefined): string {
		if (!o) return '';
		if (o.path !== undefined) return o.path;
		if (Array.isArray(o.value)) return o.value.join(', ');
		return o.value == null ? '' : String(o.value);
	}
	function operand(text: string, asPath: boolean, kind: string): Operand {
		if (asPath) return { path: text };
		if (kind === 'list')
			return {
				value: text
					.split(',')
					.map((s) => s.trim())
					.filter(Boolean)
			};
		const n = Number(text.replace(',', '.'));
		if (
			text.trim() !== '' &&
			Number.isFinite(n) &&
			(kind === 'days' || ['number', 'integer'].includes(leftType))
		)
			return { value: n };
		if (text === 'true' || text === 'false') return { value: text === 'true' };
		return { value: text };
	}
</script>

{#if condition.type === 'group'}
	{@const g = condition}
	<div class="group" class:nested={depth > 0}>
		<div class="wf-row head">
			<select
				class="wf-ctl"
				aria-label={m['workflows.cond.combine']()}
				disabled={ro}
				value={g.op}
				onchange={(e) => group(g, { op: e.currentTarget.value as 'and' | 'or' })}
			>
				<option value="and">{m['workflows.cond.all']()}</option>
				<option value="or">{m['workflows.cond.any']()}</option>
			</select>
			<label class="wf-inline">
				<input
					type="checkbox"
					disabled={ro}
					checked={g.negate}
					onchange={(e) => group(g, { negate: e.currentTarget.checked })}
				/>
				{m['workflows.cond.negate']()}
			</label>
			<span class="spacer"></span>
			{#if onremove && !ro}
				<button type="button" class="wf-icon-btn" aria-label={m['workflows.remove']()} onclick={onremove}
					><Trash size={14} /></button
				>
			{/if}
		</div>
		{#each g.items as item, i (i)}
			<Self
				condition={item}
				{stepId}
				depth={depth + 1}
				onchange={(c) => group(g, { items: g.items.map((x, j) => (j === i ? c : x)) })}
				onremove={() => group(g, { items: g.items.filter((_, j) => j !== i) })}
			/>
		{:else}
			<p class="wf-dim">{m['workflows.cond.emptyGroup']()}</p>
		{/each}
		{#if !ro}
			<div class="wf-row adds">
				<button
					type="button"
					class="wf-link"
					onclick={() =>
						group(g, { items: [...g.items, { type: 'compare', left: '', op: 'eq', right: { value: '' } }] })}
				>
					<Plus size={12} />
					{m['workflows.cond.addCompare']()}
				</button>
				{#if depth < 3}
					<button
						type="button"
						class="wf-link"
						onclick={() =>
							group(g, {
								items: [
									...g.items,
									{ type: 'group', op: g.op === 'and' ? 'or' : 'and', negate: false, items: [] }
								]
							})}
					>
						<Plus size={12} />
						{m['workflows.cond.addGroup']()}
					</button>
				{/if}
				<button
					type="button"
					class="wf-link"
					onclick={() => group(g, { items: [...g.items, { type: 'expression', expression: '' }] })}
				>
					<Plus size={12} />
					{m['workflows.cond.addExpression']()}
				</button>
			</div>
		{/if}
	</div>
{:else if condition.type === 'expression'}
	{@const c = condition}
	<div class="leaf">
		<div class="grow">
			<TemplateInput
				value={c.expression}
				mode="expression"
				{stepId}
				disabled={ro}
				label={m['workflows.cond.expression']()}
				placeholder="spool.remaining_weight < 100 && spool.location == 'Shelf'"
				onchange={(v) => onchange({ ...c, expression: v })}
			/>
		</div>
		{#if onremove && !ro}
			<button type="button" class="wf-icon-btn" aria-label={m['workflows.remove']()} onclick={onremove}
				><Trash size={14} /></button
			>
		{/if}
	</div>
{:else}
	{@const c = condition}
	{@const kind = operator?.operands ?? 'one'}
	<div class="leaf">
		<div class="left">
			<TemplateInput
				value={c.left}
				mode="expression"
				{stepId}
				disabled={ro}
				label={m['workflows.cond.left']()}
				placeholder="spool.location"
				onchange={(v) => compare(c, { left: v })}
			/>
		</div>
		<select
			class="wf-ctl op"
			aria-label={m['workflows.cond.operator']()}
			disabled={ro}
			value={c.op}
			onchange={(e) => {
				const op = ctx.catalog.operators.find((o) => o.id === e.currentTarget.value);
				const patch: Partial<CompareCondition> = { op: e.currentTarget.value };
				if (op?.operands === 'none') {
					patch.right = undefined;
					patch.right2 = undefined;
				}
				compare(c, patch);
			}}
		>
			{#each operators as o (o.id)}<option value={o.id}>{o.label}</option>{/each}
			{#if operator && !operators.includes(operator)}<option value={operator.id}>{operator.label}</option
				>{/if}
		</select>
		{#if kind !== 'none'}
			{@const asPath = c.right?.path !== undefined}
			<div class="right">
				<TemplateInput
					value={operandText(c.right)}
					mode={asPath ? 'expression' : 'text'}
					{stepId}
					disabled={ro}
					label={m['workflows.cond.right']()}
					placeholder={kind === 'list'
						? m['workflows.cond.listHint']()
						: kind === 'days'
							? m['workflows.cond.days']()
							: ''}
					onchange={(v) => compare(c, { right: operand(v, asPath, kind) })}
				/>
				{#if kind === 'one' || kind === 'two'}
					<label class="wf-inline small">
						<input
							type="checkbox"
							disabled={ro}
							checked={asPath}
							onchange={(e) => compare(c, { right: e.currentTarget.checked ? { path: '' } : { value: '' } })}
						/>
						{m['workflows.cond.compareField']()}
					</label>
				{/if}
			</div>
			{#if kind === 'two'}
				<span class="wf-dim">{m['workflows.cond.and']()}</span>
				<div class="right">
					<TemplateInput
						value={operandText(c.right2)}
						mode={c.right2?.path !== undefined ? 'expression' : 'text'}
						{stepId}
						disabled={ro}
						label={m['workflows.cond.right2']()}
						onchange={(v) => compare(c, { right2: operand(v, c.right2?.path !== undefined, kind) })}
					/>
				</div>
			{/if}
		{/if}
		{#if onremove && !ro}
			<button type="button" class="wf-icon-btn" aria-label={m['workflows.remove']()} onclick={onremove}
				><Trash size={14} /></button
			>
		{/if}
	</div>
{/if}

<style>
	.group {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.group.nested {
		border-left: 2px solid var(--accent-border);
		padding-left: 10px;
	}
	.head {
		gap: 10px;
	}
	.spacer {
		flex: 1;
	}
	.adds {
		gap: 14px;
	}
	.adds :global(.wf-link) {
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}
	.leaf {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: flex-start;
	}
	.left,
	.right {
		flex: 1 1 180px;
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.grow {
		flex: 1;
		min-width: 0;
	}
	.op {
		flex: 0 1 190px;
	}
	.small {
		font-size: 11.5px;
		min-height: 22px;
		color: var(--text-dim);
	}
</style>
