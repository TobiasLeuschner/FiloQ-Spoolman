<script lang="ts">
	// A text, template or formula input with a variable picker. In a template a picked variable
	// goes in as {{path}}; in a formula as the bare path. It goes where the cursor is.
	import Braces from '@lucide/svelte/icons/braces';
	import VariablePicker from './VariablePicker.svelte';
	import { editor, variables as variablesOf } from '$lib/workflows/context';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		value: string;
		/** template: {{...}} placeholders; expression: a formula; text: no variables. */
		mode?: 'template' | 'expression' | 'text';
		multiline?: boolean;
		mono?: boolean;
		placeholder?: string;
		label?: string;
		stepId: string | null;
		disabled?: boolean;
		invalid?: boolean;
		onchange?: (value: string) => void;
	}
	let {
		value = $bindable(),
		mode = 'template',
		multiline = false,
		mono = false,
		placeholder = '',
		label,
		stepId,
		disabled = false,
		invalid = false,
		onchange
	}: Props = $props();

	const ctx = editor();
	let open = $state(false);
	let el = $state<HTMLInputElement | HTMLTextAreaElement | null>(null);
	let vars = $derived(open ? variablesOf(ctx, stepId) : []);

	function set(v: string) {
		value = v;
		onchange?.(v);
	}

	function pick(path: string) {
		const text = mode === 'template' ? `{{${path}}}` : path;
		const current = value ?? '';
		const start = el?.selectionStart ?? current.length;
		const end = el?.selectionEnd ?? current.length;
		set(current.slice(0, start) + text + current.slice(end));
		open = false;
		requestAnimationFrame(() => {
			el?.focus();
			const pos = start + text.length;
			el?.setSelectionRange(pos, pos);
		});
	}
</script>

<div class="wrap">
	{#if multiline}
		<textarea
			bind:this={el}
			class="wf-ctl"
			class:mono={mono || mode === 'expression'}
			class:invalid
			rows="3"
			{placeholder}
			{disabled}
			aria-label={label}
			value={value ?? ''}
			oninput={(e) => set(e.currentTarget.value)}></textarea>
	{:else}
		<input
			bind:this={el}
			class="wf-ctl"
			class:mono={mono || mode === 'expression'}
			class:invalid
			{placeholder}
			{disabled}
			aria-label={label}
			value={value ?? ''}
			oninput={(e) => set(e.currentTarget.value)}
		/>
	{/if}
	{#if mode !== 'text' && !disabled}
		<button
			type="button"
			class="wf-icon-btn vars"
			title={m['workflows.vars.insert']()}
			aria-label={m['workflows.vars.insert']()}
			aria-expanded={open}
			onclick={() => (open = !open)}><Braces size={14} /></button
		>
		{#if open}
			<VariablePicker variables={vars} onpick={pick} onclose={() => (open = false)} />
		{/if}
	{/if}
</div>

<style>
	.wrap {
		position: relative;
		display: flex;
		gap: 4px;
		align-items: flex-start;
		min-width: 0;
	}
	.wrap > :global(.wf-ctl) {
		flex: 1;
		width: 100%;
	}
	.vars {
		flex: none;
		margin-top: 4px;
	}
</style>
