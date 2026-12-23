//// Neoffice — added file (no upstream equivalent): what a form a visitor may send joins to its answers.
// One guard for each of them. The server's half is commera/guest_forms.py.
import { get } from './request.js';
import { t } from './translate.js';

// The server holds back an answer sent sooner than hands can type, and a token older than half an hour.
const TOKEN_MIN_AGE = 4000;
const TOKEN_MAX_AGE = 20 * 60 * 1000;
const TOUCHES = ['keydown', 'pointerdown', 'input', 'change'];
const TURNSTILE =
	'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
// Off the screen and not `display: none`: a script that reads the page has to take it for a field. Before the start of the
// line, the one side a page never scrolls to: at the left, a page in Arabic was ten thousand pixels wide and shown empty.
const OFF_SCREEN =
	'position:absolute!important;inset-inline-start:-9999px!important;top:auto!important;width:1px!important;height:1px!important;overflow:hidden!important';

let turnstile_loading = null;

// Called when the visitor opens the <form> `element`; `name` is one of commera/guest_forms.py. Then, to send:
// await guard.send((proof) => post('questions.ask', { ...answers, ...proof }))
export function protect(element, name) {
	let taken = null;
	let touched = 0;
	let decoy = null;
	let captcha = null;

	const touch = () => {
		if (!touched) touched = Date.now();
	};
	for (const type of TOUCHES) element.addEventListener(type, touch, true);

	function take() {
		const taking = get('guest_forms.open_form', { form: name }).then(
			async (opened) => {
				decoy?.remove();
				decoy = make_decoy(opened.decoy);
				element.append(decoy);
				const at = Date.now();
				captcha ??= await draw_captcha(element, opened.turnstile_site_key);
				return { token: opened.token, at };
			},
		);
		// Said when the form is sent: nothing is asked of a visitor who only opened it.
		taking.catch(() => {});
		taken = taking;
		return taking;
	}

	async function get_proof() {
		let opened = await (taken ?? take()).catch(() => take());
		if (Date.now() - opened.at > TOKEN_MAX_AGE) opened = await take();
		await wait(TOKEN_MIN_AGE - (Date.now() - opened.at));
		const now = Date.now();
		return {
			token: opened.token,
			// Never longer than the token has existed: a second try takes a new one. A text, as each method declares it.
			elapsed: String(touched ? now - Math.max(touched, opened.at) : 0),
			captcha: captcha?.get_answer() ?? '',
			[decoy.name]: decoy.value,
		};
	}

	take();
	return {
		// A token and an answer to Cloudflare serve once: each try has its own, ready before the visitor sends again.
		async send(post_answers) {
			const proof = await get_proof();
			taken = null;
			captcha?.reset();
			try {
				return await post_answers(proof);
			} catch (error) {
				take();
				throw error;
			}
		},
	};
}

function make_decoy(name) {
	const field = document.createElement('input');
	field.type = 'text';
	field.name = name;
	field.tabIndex = -1;
	field.autocomplete = 'off';
	field.setAttribute('aria-hidden', 'true');
	field.setAttribute('style', OFF_SCREEN);
	return field;
}

function wait(duration) {
	return new Promise((resolve) => setTimeout(resolve, Math.max(duration, 0)));
}

// Above the button that sends. Without it (Cloudflare blocked) the form still goes: the server holds it back.
async function draw_captcha(element, site_key) {
	if (!site_key) return null;
	try {
		const turnstile = await load_turnstile();
		const box = document.createElement('div');
		const button = element.querySelector('[type="submit"]');
		button ? button.before(box) : element.append(box);
		const id = turnstile.render(box, { sitekey: site_key });
		return {
			get_answer: () => turnstile.getResponse(id) || '',
			reset: () => turnstile.reset(id),
		};
	} catch {
		return null;
	}
}

function load_turnstile() {
	if (globalThis.turnstile) return Promise.resolve(globalThis.turnstile);
	turnstile_loading ??= new Promise((resolve, reject) => {
		const script = document.createElement('script');
		script.src = TURNSTILE;
		script.async = true;
		script.onload = () => resolve(globalThis.turnstile);
		script.onerror = () => {
			turnstile_loading = null;
			reject(new Error(t('Could not reach the store.')));
		};
		document.head.append(script);
	});
	return turnstile_loading;
}
