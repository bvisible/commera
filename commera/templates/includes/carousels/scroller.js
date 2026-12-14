// //// Neoffice — added file (no upstream equivalent): the scroller of the product and brand carousels.
// Printed inline by the includes. A product row loops and hides idle arrows; a brand row stops at its ends.
window.commeraCarousel =
	window.commeraCarousel ||
	((root, kind) => {
		const inner = root?.querySelector('.carousel-inner');
		const items = root ? root.querySelectorAll('.item-card') : [];
		if (!inner || !items.length) return;
		const isProduct = kind === 'product';
		const dots = root.querySelector('.carousel-indicators');
		const left = root.querySelector('.carousel-btn.left');
		const right = root.querySelector('.carousel-btn.right');
		let index = 0;
		let perView = 4;
		let touchStart = 0;
		let timer = null;

		const lastIndex = () => Math.max(0, items.length - perView);

		function measurePerView() {
			if (!isProduct) {
				const width = window.innerWidth;
				return width < 576 ? 1 : width < 992 ? 2 : width < 1200 ? 3 : 4;
			}
			root.classList.toggle('compact-carousel', root.offsetWidth < 280);
			// Measured on the cards, not guessed from the container: the stylesheet sizes them by viewport.
			const first = items[0].getBoundingClientRect();
			const slot =
				items.length > 1
					? items[1].getBoundingClientRect().left - first.left
					: first.width;
			const clip = root.querySelector('.carousel-clip-container');
			return slot > 0
				? Math.max(1, Math.floor((clip.clientWidth + 2) / slot))
				: Math.min(4, items.length);
		}

		function show() {
			index = Math.max(0, Math.min(index, lastIndex()));
			const gap = isProduct ? 10 : 30;
			inner.style.transform = `translateX(-${
				index * (items[0].offsetWidth + gap)
			}px)`;
			const step = Number(dots.dataset.step || 1);
			for (const dot of dots.querySelectorAll('.indicator')) {
				dot.classList.toggle(
					'active',
					Math.abs(Number(dot.dataset.index) - index) < step / 2,
				);
			}
			if (isProduct) {
				const display = items.length > perView ? '' : 'none';
				left.style.display = right.style.display = dots.style.display = display;
			} else {
				left.disabled = index === 0;
				right.disabled = index >= lastIndex();
			}
		}

		function measure() {
			perView = measurePerView();
			const count = Math.max(1, items.length - perView + 1);
			const step = isProduct ? 1 : Math.max(1, Math.floor(count / 8));
			dots.dataset.step = step;
			dots.innerHTML = '';
			for (let i = 0; i < count; i += step) {
				const dot = document.createElement('span');
				dot.className = 'indicator';
				dot.dataset.index = i;
				dot.addEventListener('click', () => go(i));
				dots.appendChild(dot);
			}
			show();
		}

		function stop() {
			clearInterval(timer);
		}

		function play() {
			stop();
			if (items.length <= perView) return;
			timer = setInterval(() => {
				index = index < lastIndex() ? index + 1 : 0;
				show();
			}, 5000);
		}

		function go(target) {
			index = target;
			show();
			play();
		}

		function next() {
			go(index < lastIndex() ? index + 1 : isProduct ? 0 : index);
		}

		function previous() {
			go(index > 0 ? index - 1 : isProduct ? lastIndex() : 0);
		}

		left.addEventListener('click', previous);
		right.addEventListener('click', next);
		inner.addEventListener(
			'touchstart',
			(event) => {
				touchStart = event.changedTouches[0].screenX;
			},
			{ passive: true },
		);
		inner.addEventListener('touchend', (event) => {
			const distance = event.changedTouches[0].screenX - touchStart;
			if (distance < -50) next();
			if (distance > 50) previous();
		});
		inner.addEventListener('mouseenter', stop);
		inner.addEventListener('mouseleave', play);
		window.addEventListener('resize', measure);
		window.addEventListener('load', measure);
		measure();
		play();
	});
