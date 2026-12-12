document.addEventListener('DOMContentLoaded', () => {
  const section = document.querySelector('#skills');
  const track = section?.querySelector('.unified-grid');
  const previous = section?.querySelector('.gallery-prev');
  const next = section?.querySelector('.gallery-next');
  if (!track || !previous || !next) return;

  const updateControls = () => {
    previous.disabled = track.scrollLeft <= 1;
    next.disabled = track.scrollLeft + track.clientWidth >= track.scrollWidth - 1;
  };
  const slide = (direction) => {
    const card = track.querySelector('.unified-card');
    const gap = parseFloat(getComputedStyle(track).gap) || 0;
    track.scrollBy({ left: direction * ((card?.getBoundingClientRect().width || track.clientWidth) + gap), behavior: 'smooth' });
  };
  previous.addEventListener('click', () => slide(-1));
  next.addEventListener('click', () => slide(1));
  track.addEventListener('scroll', updateControls, { passive: true });
  window.addEventListener('resize', updateControls);
  updateControls();
});
