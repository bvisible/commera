//// Neoffice — added file (no upstream equivalent)
// What the product page adds to upstream's `product_form` (storefront.js): films, full screen, stock line, panels.

const ZOOM_STEPS = [1, 1.5, 2, 3, 4];
const MAX_ZOOM = ZOOM_STEPS.at(-1);
const PRESS_DISTANCE = 6;
const DOUBLE_PRESS = 350;
const SWIPE_DISTANCE = 60;
const PAN_STEP = 80;

// Copies getters as getters: spreading `form` would freeze them at their first value.
function extend_component(form, additions) {
	return Object.defineProperties(
		form,
		Object.getOwnPropertyDescriptors(additions),
	);
}

function clamp(value, limit) {
	return Math.min(Math.max(value, -limit), limit) || 0;
}

// The size a picture takes in its box, as `object-fit: contain` draws it.
function get_drawn_size(box, picture) {
	if (!picture.width || !picture.height) return box;
	const ratio = Math.min(
		box.width / picture.width,
		box.height / picture.height,
	);
	return { width: picture.width * ratio, height: picture.height * ratio };
}

// Keeps the picture over the box: it moves only as far as its own edges.
function keep_in_box(zoom, box, drawn) {
	return {
		scale: zoom.scale,
		x: clamp(zoom.x, Math.max((drawn.width * zoom.scale - box.width) / 2, 0)),
		y: clamp(zoom.y, Math.max((drawn.height * zoom.scale - box.height) / 2, 0)),
	};
}

// The point under the pointer stays under it. `point` is measured from the middle of the box.
function zoom_around(zoom, scale, point = { x: 0, y: 0 }) {
	const wanted = Math.min(Math.max(scale, 1), MAX_ZOOM);
	const change = wanted / zoom.scale;
	return {
		scale: wanted,
		x: point.x - (point.x - zoom.x) * change,
		y: point.y - (point.y - zoom.y) * change,
	};
}

function get_next_zoom_step(scale, direction) {
	return direction > 0
		? ZOOM_STEPS.find((step) => step > scale + 0.01) ?? MAX_ZOOM
		: ZOOM_STEPS.findLast((step) => step < scale - 0.01) ?? 1;
}

// Scrolls the strip alone: scrollIntoView would move the page too.
function keep_in_sight(strip, index) {
	const item = strip?.children[index];
	if (!item) return;
	const { offsetLeft: left, offsetTop: top } = item;
	strip.scrollTo({
		left: left - (strip.clientWidth - item.offsetWidth) / 2,
		top: top - (strip.clientHeight - item.offsetHeight) / 2,
		behavior: 'smooth',
	});
}

function product_page(form, page) {
	const start_form = form.init;
	const pointers = new Map();
	let gesture = null;
	let last_press = -Infinity;

	return extend_component(form, {
		photos: page.photos,
		awaited: [],
		playing: '',
		zoomed: false,
		zoom: { scale: 1, x: 0, y: 0 },
		loaded_photo: '',
		grabbed: false,
		pinched: false,

		init() {
			start_form.call(this);
			this.$watch('image', () => {
				this.playing = '';
				this.reset_zoom();
				this.$nextTick(() => {
					keep_in_sight(this.$refs.thumbnails, this.image);
					keep_in_sight(this.$refs.zoom_thumbnails, this.image);
				});
			});
			const bar = this.$root.querySelector('[data-buy-bar]');
			this.finish_notify_request();
			// A page without a cart button has no button to pass: its bar is there from the start, on a phone.
			if (bar && !this.$refs.add_button) {
				document.body.classList.toggle(
					'has-buy-bar',
					getComputedStyle(bar).display !== 'none',
				);
			}
		},

		get size() {
			return page.sizes[this.variant?.id] ?? null;
		},

		get stock() {
			const from = this.source && `${this.variant.id}|${this.source.warehouse}`;
			return page.sources[from] ?? this.size?.stock ?? null;
		},

		// Under the price in the bar of a phone: the stock, or the guarantee of a unit that is one of a kind.
		get bar_note() {
			return this.stock?.short ?? this.size?.note ?? '';
		},

		// The chosen stock comes from a supplier, or the size sells beyond an empty shelf: it is ordered.
		get to_order() {
			return this.source ? this.source.from_supplier : !!this.size?.to_order;
		},

		// The cart button gives way: the unit is sold, or the shop offers to write when the size is back.
		get closed() {
			return !!(this.size?.sold || this.size?.notify);
		},

		// Another size or stock of this value can still be asked for, though none can be bought.
		is_offered(option_index, value_index) {
			const wanted = this.get_options_through(option_index, value_index);
			return (
				this.is_available(option_index, value_index) ||
				form.variants.some(
					(variant) =>
						page.sizes[variant.id]?.notify &&
						commera.product.has_options(variant, wanted),
				)
			);
		},

		get is_awaited() {
			return !!this.size?.awaited || this.awaited.includes(this.variant?.id);
		},

		// A visitor signs in first and comes back to a page that finishes the request.
		async notify_me() {
			if (this.busy || this.is_awaited || !this.variant) return;
			const { id } = this.variant;
			if (form.is_guest) {
				const url = new URL(location.href);
				url.searchParams.set('variant', id);
				url.searchParams.set('notify_me', '1');
				this.$dispatch('open-auth', { redirect: url.pathname + url.search });
				return;
			}
			await this.save(async () => {
				await commera.products.notify_when_in_stock(id);
				this.awaited = [...this.awaited, id];
			}, 'notify_me');
		},

		finish_notify_request() {
			const url = new URL(location.href);
			if (!url.searchParams.has('notify_me')) return;
			url.searchParams.delete('notify_me');
			history.replaceState(history.state, '', url);
			if (!form.is_guest && this.size?.notify) this.notify_me();
		},

		get_reference(name) {
			return this.size?.references[name] ?? '';
		},

		// The full screen view

		get zoom_source() {
			if (!this.zoomed || !this.photos[this.image]) return '';
			const { full, fallback } = this.photos[this.image];
			// What the page already shows, until the large one is there.
			return this.loaded_photo === full
				? full
				: this.get_shown_source() || fallback;
		},

		get zoom_style() {
			const { x, y, scale } = this.zoom;
			return {
				transform: `translate(${x}px, ${y}px) scale(${scale})`,
				transition: this.grabbed ? 'none' : '',
			};
		},

		get zoom_label() {
			return new Intl.NumberFormat(document.documentElement.lang || undefined, {
				style: 'percent',
			}).format(this.zoom.scale);
		},

		get_shown_source() {
			return (
				this.$refs.gallery?.children[this.image]?.querySelector('img')
					?.currentSrc ?? ''
			);
		},

		// A defect beside its words: in the gallery next to them, in full screen on a phone, where it is out of sight.
		show_photo(index) {
			if (matchMedia('(width < 48rem)').matches) this.open_zoom(index);
			else this.image = index;
		},

		open_zoom(index = this.image) {
			this.image = index;
			this.playing = '';
			this.zoomed = true;
			this.reset_zoom();
			this.$nextTick(() => keep_in_sight(this.$refs.zoom_thumbnails, index));
		},

		close_zoom() {
			this.zoomed = false;
			this.playing = '';
			this.$nextTick(() => this.scroll_rail_to_image());
		},

		reset_zoom() {
			pointers.clear();
			gesture = null;
			this.grabbed = false;
			this.zoom = { scale: 1, x: 0, y: 0 };
			this.load_large_photo();
		},

		load_large_photo() {
			const source = this.photos[this.image]?.full;
			if (!this.zoomed || !source || this.loaded_photo === source) return;
			const picture = new Image();
			picture.onload = () => {
				if (this.photos[this.image]?.full === source)
					this.loaded_photo = source;
			};
			picture.src = source;
		},

		get_zoom_sizes() {
			const picture = this.$refs.zoom_photo;
			const box = {
				width: picture.clientWidth,
				height: picture.clientHeight,
			};
			const drawn = get_drawn_size(box, {
				width: picture.naturalWidth,
				height: picture.naturalHeight,
			});
			return { box, drawn };
		},

		get_point(event) {
			const stage = this.$refs.stage.getBoundingClientRect();
			return {
				x: event.clientX - stage.left - stage.width / 2,
				y: event.clientY - stage.top - stage.height / 2,
			};
		},

		set_zoom(zoom) {
			const { box, drawn } = this.get_zoom_sizes();
			this.zoom = keep_in_box(zoom, box, drawn);
		},

		move_photo(x, y) {
			this.set_zoom({
				...this.zoom,
				x: this.zoom.x + x,
				y: this.zoom.y + y,
			});
		},

		step_zoom(direction, point) {
			if (!this.photos[this.image]) return;
			const scale = get_next_zoom_step(this.zoom.scale, direction);
			this.set_zoom(zoom_around(this.zoom, scale, point));
		},

		// A press enlarges twice, the next one shows the whole picture again.
		toggle_zoom(point) {
			this.set_zoom(zoom_around(this.zoom, this.zoom.scale > 1 ? 1 : 2, point));
		},

		roll_photo(event) {
			const change = Math.exp(-event.deltaY * (event.ctrlKey ? 0.01 : 0.002));
			this.set_zoom(
				zoom_around(this.zoom, this.zoom.scale * change, this.get_point(event)),
			);
		},

		grab_photo(event) {
			if (event.pointerType === 'mouse' && event.button) return;
			event.currentTarget.setPointerCapture(event.pointerId);
			pointers.set(event.pointerId, this.get_point(event));
			this.start_gesture(pointers.size === 1);
		},

		start_gesture(alone) {
			const [first, second] = [...pointers.values()];
			gesture = {
				zoom: this.zoom,
				from: first,
				moved: gesture?.moved ?? 0,
				pressed: alone && !gesture,
				pinch: second && {
					distance: Math.hypot(second.x - first.x, second.y - first.y),
					middle: { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 },
				},
			};
			this.grabbed = true;
		},

		drag_photo(event) {
			if (!gesture || !pointers.has(event.pointerId)) return;
			pointers.set(event.pointerId, this.get_point(event));
			const [first, second] = [...pointers.values()];
			if (gesture.pinch && second) {
				this.pinch_photo(first, second);
				return;
			}
			const x = first.x - gesture.from.x;
			const y = first.y - gesture.from.y;
			gesture.moved = Math.max(gesture.moved, Math.hypot(x, y));
			if (gesture.zoom.scale > 1) {
				this.set_zoom({
					...gesture.zoom,
					x: gesture.zoom.x + x,
					y: gesture.zoom.y + y,
				});
			} else if (event.pointerType !== 'mouse') {
				// The whole picture follows the finger, to the next one.
				this.zoom = { scale: 1, x, y: 0 };
			}
		},

		pinch_photo(first, second) {
			const { distance, middle } = gesture.pinch;
			const now = { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 };
			const spread = Math.hypot(second.x - first.x, second.y - first.y);
			const zoom = zoom_around(
				gesture.zoom,
				gesture.zoom.scale * (spread / (distance || 1)),
				middle,
			);
			gesture.moved = Number.POSITIVE_INFINITY;
			this.pinched = true;
			this.set_zoom({
				...zoom,
				x: zoom.x + now.x - middle.x,
				y: zoom.y + now.y - middle.y,
			});
		},

		drop_photo(event, count) {
			if (!pointers.delete(event.pointerId) || !gesture) return;
			if (pointers.size) {
				// One finger is left of two: the picture goes on from where it is.
				this.start_gesture(false);
				return;
			}
			const { moved, pressed, zoom } = gesture;
			const swiped = zoom.scale === 1 && this.zoom.scale === 1 && this.zoom.x;
			gesture = null;
			this.grabbed = false;
			if (event.type !== 'pointercancel' && pressed && moved < PRESS_DISTANCE) {
				// The second press of a double one would undo the first.
				const repeated = event.timeStamp - last_press < DOUBLE_PRESS;
				last_press = event.timeStamp;
				if (!repeated) this.toggle_zoom(this.get_point(event));
			} else if (swiped) {
				this.finish_swipe(swiped, count);
			}
		},

		finish_swipe(distance, count) {
			this.zoom = { scale: 1, x: 0, y: 0 };
			if (Math.abs(distance) < SWIPE_DISTANCE || count < 2) return;
			const forward = distance < 0 !== is_right_to_left();
			this.move_image(forward ? 1 : -1, count);
		},

		steer_zoom(event, count) {
			const { key } = event;
			if (event.target.closest('video, iframe') && key !== 'Escape') return;
			const steps = {
				ArrowLeft: [PAN_STEP, 0],
				ArrowRight: [-PAN_STEP, 0],
				ArrowUp: [0, PAN_STEP],
				ArrowDown: [0, -PAN_STEP],
			};
			if (key === 'Escape') this.close_zoom();
			else if (key === '+' || key === '=') this.step_zoom(1);
			else if (key === '-') this.step_zoom(-1);
			else if (key === '0') this.reset_zoom();
			else if (steps[key]) this.steer_photo(key, steps[key], count);
			else return;
			event.preventDefault();
			event.stopPropagation();
		},

		// An enlarged picture moves to its edge first, then gives way to the next one.
		steer_photo(key, [x, y], count) {
			const before = this.zoom;
			if (before.scale > 1) this.move_photo(x, y);
			const moved = this.zoom.x !== before.x || this.zoom.y !== before.y;
			if (moved || !x || count < 2) return;
			const forward = (key === 'ArrowRight') !== is_right_to_left();
			this.move_image(forward ? 1 : -1, count);
		},
	});
}

function is_right_to_left() {
	return document.documentElement.dir === 'rtl';
}

// The panels under the promises: several stay open. `opened` holds the ones open at first.
function product_panels(section_id, { opened, opened_on_phone }) {
	return {
		opened: [],

		init() {
			const phone = matchMedia('(width < 48rem)').matches;
			this.opened = [...(phone ? opened_on_phone : opened)];
		},

		is_open(key) {
			return this.opened.includes(key);
		},

		toggle(key) {
			this.opened = this.is_open(key)
				? this.opened.filter((other) => other !== key)
				: [...this.opened, key];
		},

		// The theme editor shows the block a merchant picks.
		select(event) {
			if (event.detail.section !== section_id) return;
			const block = [
				...this.$root.querySelectorAll('[data-commera-block]'),
			].find((element) => element.dataset.commeraBlock === event.detail.id);
			const key = block?.dataset.accordionKey;
			if (key && !this.is_open(key)) this.toggle(key);
		},
	};
}
