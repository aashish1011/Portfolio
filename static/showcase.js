const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

for (const image of document.querySelectorAll('.skill-media img')) {
  image.addEventListener('error', () => image.remove(), { once: true });
  if (image.complete && !image.naturalWidth) image.remove();
}

for (const gallery of document.querySelectorAll('[data-gallery]')) {
  const track = gallery.querySelector('.gallery-track');
  if (!track) continue;

  const controls = gallery.querySelector('.gallery-controls');
  const [previous, next] = controls.querySelectorAll('button');

  function updateControls() {
    const remaining = track.scrollWidth - track.clientWidth;
    controls.hidden = remaining <= 1;
    previous.disabled = track.scrollLeft <= 1;
    next.disabled = track.scrollLeft >= remaining - 1;
  }

  for (const button of [previous, next]) {
    button.addEventListener('click', () => {
      const cardWidth = track.firstElementChild.getBoundingClientRect().width;
      const gap = parseFloat(getComputedStyle(track).columnGap);
      track.scrollBy({
        left: Number(button.dataset.direction) * (cardWidth + gap),
        behavior: reducedMotion.matches ? 'instant' : 'smooth',
      });
    });
  }

  track.addEventListener('scroll', updateControls, { passive: true });
  const observer = new ResizeObserver(updateControls);
  observer.observe(track);
  updateControls();
}

const menu = document.querySelector('.menu');
const links = document.querySelector('.navlinks');
function setMenu(open) {
  links.classList.toggle('open', open);
  menu.setAttribute('aria-expanded', String(open));
  menu.textContent = open ? 'Close' : 'Menu';
}
menu.addEventListener('click', () => setMenu(!links.classList.contains('open')));
links.addEventListener('click', () => setMenu(false));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && links.classList.contains('open')) {
    setMenu(false);
    menu.focus();
  }
});

// Older browsers use a one-time entrance in place of scroll-driven motion.
const scrollAnimations = CSS.supports('animation-timeline: view()') &&
  CSS.supports('animation-range: cover 0% cover 20%');
if (!scrollAnimations && !reducedMotion.matches && 'IntersectionObserver' in window) {
  const reveal = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add('arrived');
      reveal.unobserve(entry.target);
    }
  });
  document.querySelectorAll('.split, .gallery-card, .section-head').forEach(item => reveal.observe(item));
}
