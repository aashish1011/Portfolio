for (const image of document.querySelectorAll('.skill-media img')) {
  image.addEventListener('error', () => image.remove(), { once: true });
  if (image.complete && !image.naturalWidth) image.remove();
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

// Fade blocks in the first time they scroll into view.
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
if (!reducedMotion && 'IntersectionObserver' in window) {
  const reveal = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.replace('reveal-wait', 'reveal');
      reveal.unobserve(entry.target);
      // Hand transforms back to the hover styles once the entrance is done.
      entry.target.addEventListener('animationend', () => entry.target.classList.remove('reveal'), { once: true });
    }
  });
  const blocks = document.querySelectorAll('.section-head, .about > *, .skill-tile, .project-tile, .contact-card, .case-block');
  for (const block of blocks) {
    // Anything already on screen stays put.
    if (block.getBoundingClientRect().top < window.innerHeight) continue;
    block.classList.add('reveal-wait');
    reveal.observe(block);
  }
}
