//// Neoffice — added file (no upstream equivalent): a question about a product, sent from its page.
import { protect } from './guest_form.js';
import { post } from './request.js';

// One of commera/guest_forms.py.
const FORM = 'commera:question';

// Called when the visitor opens the <form>: what it returns sends the answers, with the proof the server asks for.
export function open(form) {
	const guard = protect(form, FORM);
	return {
		ask: (answers) =>
			guard.send((proof) => post('questions.ask', { ...answers, ...proof })),
	};
}
