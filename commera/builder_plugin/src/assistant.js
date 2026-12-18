//// Neoffice — added file (no upstream equivalent): the name Builder's assistant goes by on this instance.
//// Builder inlines it as `window.assistant_name` before the editor starts (builder/www/_builder.py, get_boot;
//// "Nora" on Neoffice). Upstream's own label, "Bob", is what an instance without a host name keeps.

/** What the assistant is called in the words this plugin shows. */
export const assistantName = () =>
	window.assistant_name || window.capabilities?.ai?.assistant_name || 'Bob';
