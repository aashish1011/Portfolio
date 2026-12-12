const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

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
