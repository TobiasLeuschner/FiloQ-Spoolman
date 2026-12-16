import * as m from '$lib/paraglide/messages';
import { keyPart } from '$lib/utils/messageKey';

// Labels for server-side names (event types, providers, fields). Unknown names fall back to
// the name itself, so a newer server never shows a blank.

const messages = m as unknown as Record<string, (() => string) | undefined>;

export const eventLabel = (name: string): string =>
	messages[`notifications.event.${keyPart(name)}`]?.() ?? name;
export const severityLabel = (name: string): string =>
	messages[`notifications.severity.${keyPart(name)}`]?.() ?? name;
export const providerLabel = (name: string): string =>
	messages[`notifications.provider.${keyPart(name)}`]?.() ?? name;
export const fieldLabel = (name: string): string =>
	messages[`notifications.field.${keyPart(name)}`]?.() ?? name;
export const optionLabel = (name: string): string =>
	messages[`notifications.option.${keyPart(name)}`]?.() ?? name;
export const deliveryLabel = (name: string): string =>
	messages[`notifications.delivery.${keyPart(name)}`]?.() ?? name;
