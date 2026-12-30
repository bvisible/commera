//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { get_return_offer, make_return_form } from '../returns.js';

const DAMAGED = {
	name: 'r1',
	label: 'Damaged',
	offers: ['exchange', 'refund'],
	paid_by: 'shop',
};
const SIZE = {
	name: 'r2',
	label: 'Wrong size',
	offers: ['exchange', 'refund'],
	paid_by: 'customer',
};
const MIND = {
	name: 'r3',
	label: 'Changed my mind',
	offers: ['refund'],
	paid_by: 'customer',
};
const SWAP = {
	name: 'r4',
	label: 'Broken',
	offers: ['exchange'],
	paid_by: 'shop',
};
const CHOICES = [
	{ item_code: 'APRON-S', label: 'S', state: 'in_stock' },
	{ item_code: 'APRON-M', label: 'M', state: 'current' },
	{ item_code: 'APRON-L', label: 'L', state: 'in_stock' },
	{ item_code: 'APRON-XL', label: 'XL', state: 'sold_out' },
];
const OPTIONS = {
	reasons: [DAMAGED, SIZE, MIND, SWAP],
	refund_method: 'TWINT',
	exchange: {
		'APRON-M': { same: true, option: 'Taille', choices: CHOICES },
		MUG: { same: true, option: null, choices: [] },
	},
	refunds: { 'APRON-M': 45, MUG: 18 },
	return_label: 'swiss_post',
	in_store: null,
};
const APRON = {
	item_code: 'APRON-M',
	title: 'Linen apron',
	max_qty: 1,
	rate: 45,
};
const MUG = { item_code: 'MUG', title: 'Stoneware mug', max_qty: 3, rate: 18 };

function open_form({ items = [APRON, MUG], ...options } = {}) {
	return make_return_form({ items, currency: 'CHF', ...OPTIONS, ...options });
}

beforeEach(() => {
	globalThis.commera_storefront_config = {
		language: 'fr',
		number_format: "#'###.##",
		store_currency: 'CHF',
		money_formats: {
			CHF: { precision: 2, fraction_precision: 2, is_sign: false },
		},
	};
});

test('a wrong size asks for another one in stock', () => {
	const offer = get_return_offer(OPTIONS, 'APRON-M', 'r2');
	assert.equal(offer.exchange, 'choices');
	assert.equal(offer.refund, true);
	assert.deepEqual(offer.choices, CHOICES);
});

test('damaged goods are changed for the same item, new, even where there are sizes', () => {
	assert.equal(get_return_offer(OPTIONS, 'APRON-M', 'r1').exchange, 'same');
	assert.equal(get_return_offer(OPTIONS, 'MUG', 'r1').exchange, 'same');
});

test('a reason that offers no exchange leaves the refund alone', () => {
	const offer = get_return_offer(OPTIONS, 'APRON-M', 'r3');
	assert.equal(offer.exchange, null);
	assert.equal(offer.refund, true);
});

test('nothing in stock leaves the refund alone, even for a reason that offers only the exchange', () => {
	const exchange = { MUG: { same: false, option: null, choices: [] } };
	for (const reason of ['r1', 'r4']) {
		const offer = get_return_offer({ ...OPTIONS, exchange }, 'MUG', reason);
		assert.deepEqual([offer.exchange, offer.refund], [null, true]);
	}
	assert.equal(
		get_return_offer({ ...OPTIONS, exchange: {} }, 'MUG', 'r1').exchange,
		null,
	);
});

test('no other size in stock: the refund, and the same item only where the shop refunds nothing', () => {
	const choices = CHOICES.map((choice) =>
		choice.state === 'in_stock' ? { ...choice, state: 'sold_out' } : choice,
	);
	const exchange = { 'APRON-M': { same: true, option: 'Taille', choices } };
	const read = (reasons) => {
		const options = { ...OPTIONS, exchange, reasons };
		const offer = get_return_offer(options, 'APRON-M', 'r2');
		return [offer.exchange, offer.refund];
	};
	assert.deepEqual(read([SIZE]), [null, true]);
	assert.deepEqual(read([{ ...SIZE, offers: ['exchange'] }]), ['same', false]);
	exchange['APRON-M'].same = false;
	assert.deepEqual(read([{ ...SIZE, offers: ['exchange'] }]), [null, true]);
});

test('an item that has no sizes is refunded when the buyer pays the way back', () => {
	assert.equal(get_return_offer(OPTIONS, 'MUG', 'r2').exchange, null);
});

test('nothing is offered before a reason is chosen, and a shop with no reasons refunds', () => {
	assert.equal(get_return_offer(OPTIONS, 'MUG', ''), null);
	assert.deepEqual(
		[
			get_return_offer({ reasons: [] }, 'MUG', '').exchange,
			get_return_offer({}, 'MUG').refund,
		],
		[null, true],
	);
});

test('the choice starts again when the reason changes', () => {
	const form = open_form();
	form.selected = ['APRON-M'];
	form.choose_reason('APRON-M', 'r2');
	form.choose_item('APRON-M', 'APRON-L');
	assert.equal(form.get_wish('APRON-M'), 'exchange');
	assert.equal(form.get_choice('APRON-M').label, 'L');

	form.choose_reason('APRON-M', 'r1');
	assert.equal(form.get_wish('APRON-M'), '');
	assert.equal(form.get_choice('APRON-M'), undefined);
	assert.equal(form.get_problem('APRON-M'), 'wish');
});

test('a single way out needs no choice', () => {
	const form = open_form();
	form.choose_reason('MUG', 'r3');
	assert.equal(form.get_wish('MUG'), 'refund');
	form.choose_reason('MUG', 'r4');
	assert.equal(form.get_wish('MUG'), 'exchange');
	assert.equal(form.get_problem('MUG'), '');
});

test('choosing the refund lets the size go', () => {
	const form = open_form();
	form.choose_reason('APRON-M', 'r2');
	form.choose_item('APRON-M', 'APRON-L');
	form.choose_wish('APRON-M', 'refund');
	assert.equal(form.get_choice('APRON-M'), undefined);
	assert.equal(form.get_problem('APRON-M'), '');
	form.choose_wish('APRON-M', 'exchange');
	assert.equal(form.get_problem('APRON-M'), 'choice');
});

test('two items can want two different things, and carry only what they need', () => {
	const form = open_form();
	form.selected = ['APRON-M', 'MUG'];
	form.choose_reason('APRON-M', 'r2');
	form.choose_item('APRON-M', 'APRON-L');
	form.choose_reason('MUG', 'r3');
	form.word = '  Sleeves too short ';
	form.qtys.MUG = 2;
	assert.equal(form.check(), true);
	assert.deepEqual(form.get_request(), {
		items: [
			{
				item_code: 'APRON-M',
				qty: 1,
				reason: 'r2',
				wish: 'exchange',
				exchange_item: 'APRON-L',
			},
			{ item_code: 'MUG', qty: 2, reason: 'r3', wish: 'refund' },
		],
		more: { word: 'Sleeves too short', photos: [] },
	});
});

test('the same item, new, is asked by its own code', () => {
	const form = open_form();
	form.selected = ['MUG'];
	form.choose_reason('MUG', 'r1');
	form.choose_wish('MUG', 'exchange');
	assert.equal(form.get_request().items[0].exchange_item, 'MUG');
});

test('what is missing is said item by item, once the buyer tries to send', () => {
	const form = open_form();
	assert.equal(form.lacks_items, false);
	assert.equal(form.check(), false);
	assert.equal(form.lacks_items, true);

	form.selected = ['APRON-M', 'MUG'];
	form.choose_reason('MUG', 'r3');
	assert.equal(form.lacks_items, false);
	assert.equal(form.check(), false);
	assert.equal(form.lacks('APRON-M', 'reason'), true);
	assert.equal(form.lacks('MUG', 'reason'), false);
	form.choose_reason('APRON-M', 'r2');
	assert.equal(form.lacks('APRON-M', 'reason'), false);
	assert.equal(form.lacks('APRON-M', 'wish'), true);
});

test('one item to return is the one meant', () => {
	assert.deepEqual(open_form({ items: [MUG] }).selected, ['MUG']);
	assert.deepEqual(open_form().selected, []);
});

test('the way back is said for who pays it, with the items when both do', () => {
	const form = open_form();
	form.selected = ['APRON-M', 'MUG'];
	assert.deepEqual(form.ways, { shop: [], customer: [] });
	form.choose_reason('APRON-M', 'r2');
	assert.deepEqual(form.ways, { shop: [], customer: ['Linen apron'] });
	assert.equal(form.has_two_ways, false);
	form.choose_reason('MUG', 'r1');
	assert.deepEqual(form.ways, {
		shop: ['Stoneware mug'],
		customer: ['Linen apron'],
	});
	assert.equal(form.has_two_ways, true);
	form.selected = ['MUG'];
	assert.deepEqual(form.ways.customer, []);
});

test('an item that came with a prepaid label goes back free, whatever the reason, and no photo is asked for a change of mind', () => {
	const form = open_form({ prepaid: ['MUG'] });
	form.selected = ['APRON-M', 'MUG'];
	form.choose_reason('APRON-M', 'r3');
	form.choose_reason('MUG', 'r3');
	assert.deepEqual(form.ways, {
		shop: ['Stoneware mug'],
		customer: ['Linen apron'],
	});
	assert.equal(form.wants_photos, false);
});

test('photos are asked when something is wrong with the goods, and only then sent', () => {
	const form = open_form();
	form.selected = ['MUG'];
	form.choose_reason('MUG', 'r1');
	assert.equal(form.wants_photos, true);
	form.photos = ['data:image/jpeg;base64,AA=='];
	assert.equal(form.get_request().more.photos.length, 1);
	form.choose_reason('MUG', 'r3');
	assert.equal(form.wants_photos, false);
	assert.deepEqual(form.get_request().more.photos, []);
});

test('the refund says its amount and its way, for the units sent back', () => {
	const form = open_form();
	const plain = (text) => text.replace(/[\u00a0\u202f]/g, ' ');
	assert.equal(
		plain(form.get_refund_text('MUG', '{0} par {1}')),
		'CHF 54.00 par TWINT',
	);
	form.qtys.MUG = 1;
	assert.equal(
		plain(form.get_refund_text('MUG', '{0} par {1}')),
		'CHF 18.00 par TWINT',
	);
	const other = open_form({ refund_method: null, refunds: {} });
	assert.equal(
		plain(other.get_refund_text('APRON-M', '{0} par {1}')),
		'CHF 45.00',
	);
});

test('the refund is rounded to the coin of the order, once', () => {
	const plain = (form) => form.get_refund_text('MUG', '{0} par {1}').replace(/[\u00a0\u202f]/g, ' ');
	const form = open_form({ refund_method: null, refunds: { MUG: 64.86 }, coin: 0.05 });
	form.qtys.MUG = 1;
	assert.equal(plain(form), 'CHF 64.85');
	form.qtys.MUG = 3; // 194.58, not three times 64.85
	assert.equal(plain(form), 'CHF 194.60');
	const exact = open_form({ refund_method: null, refunds: { MUG: 10.026667 }, coin: 0 });
	assert.equal(plain(exact), 'CHF 30.08');
});

test('the size of an item is said with its name, where the page has others', () => {
	const form = open_form();
	const [option] = [OPTIONS.exchange['APRON-M'].option];
	assert.equal(form.get_size_text({ item_code: 'APRON-M', size: 'M' }), `${option} M`);
	assert.equal(form.get_size_text({ item_code: 'MUG', size: 'Sage' }), 'Sage');
});

test('the stock is said for the size chosen, then for those sold out', () => {
	const form = open_form();
	const words = {
		inStock: '{0} : en stock, au même prix.',
		soldOut: '{0} : épuisé.',
	};
	form.choose_reason('APRON-M', 'r2');
	assert.equal(form.get_stock_text('APRON-M', words), 'XL : épuisé.');
	form.choose_item('APRON-M', 'APRON-L');
	assert.equal(
		form.get_stock_text('APRON-M', words),
		'L : en stock, au même prix. XL : épuisé.',
	);
});

test('the name of the choice is a word of the sentence, except in German', () => {
	const form = open_form();
	form.choose_reason('APRON-M', 'r2');
	assert.equal(
		form.get_choice_text('APRON-M', 'Choisissez votre {0}', 'fr'),
		'Choisissez votre taille',
	);
	assert.equal(
		form.get_choice_text('APRON-M', 'Wählen Sie: {0}', 'de-CH'),
		'Wählen Sie: Taille',
	);
});

test('the quantity stays between one and what was bought', () => {
	const form = open_form();
	assert.equal(form.qtys.MUG, 3);
	form.step_qty('MUG', 1);
	assert.equal(form.qtys.MUG, 3);
	form.step_qty('MUG', -5);
	assert.equal(form.qtys.MUG, 1);
});

test('?return=1&item= opens the drawer on that item, and the address forgets it', () => {
	const page = 'https://shop.test/fr/account/orders/detail?order_id=SO-1';
	const open = (form, href) => {
		const left = [];
		const history = { state: 7, replaceState: (...sent) => left.push(sent) };
		return [form.open_from({ href }, history), ...left];
	};
	const form = open_form();
	assert.deepEqual(open(form, page), [false]);
	assert.deepEqual(open(form, `${page}&return=1&item=MUG#x`), [
		true,
		[7, '', `${page}#x`],
	]);
	assert.deepEqual(form.selected, ['MUG']);

	const unknown = open_form();
	assert.deepEqual(open(unknown, `${page}&return=1&item=GONE`), [
		true,
		[7, '', page],
	]);
	assert.deepEqual(unknown.selected, []);
	assert.deepEqual(open(open_form({ items: [] }), `${page}&return=1`), [false]);
});
